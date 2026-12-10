//! hooky's own failure path, and the one answer each process writes.
//!
//! A failure of hooky itself (a panic, a bad hooks file, its own deadline)
//! blocks on PreToolUse and lets every other event through: a broken guard
//! path must not silently allow tool calls, and a block on Stop could loop.
//! A failing handler stays a non-blocking error, as Claude Code treats it.
//! Whatever ends hooky early (a signal, a panic, its deadline) kills the sync
//! handlers still running; async handlers are detached and keep going.

use std::io::Write;
use std::process::exit;
use std::sync::atomic::{AtomicI32, Ordering};
use std::sync::{Mutex, OnceLock};
use std::thread;
use std::time::Duration;

use crate::{event, guards, run};

static EVENT: OnceLock<String> = OnceLock::new();
/// Exit code of the response already written, or -1 before then.
static EMITTED: AtomicI32 = AtomicI32::new(-1);
static EMIT: Mutex<()> = Mutex::new(());

/// Names the event hooky answers, so a failure from here on fails closed on
/// PreToolUse.
pub fn set_event(event: &str) {
    let _ = EVENT.set(event.to_string());
}

/// Whether `set_event` named an event, so a failure answers the harness
/// rather than printing usage.
pub fn has_event() -> bool {
    EVENT.get().is_some()
}

/// Writes the response once. The watchdog and the panic hook race the main
/// thread here, and only the first writer counts.
pub fn emit(stdout: &[u8], stderr: &[u8], code: i32) {
    let _guard = EMIT.lock().unwrap_or_else(|p| p.into_inner());
    if EMITTED.load(Ordering::SeqCst) >= 0 {
        return;
    }
    let mut out = std::io::stdout().lock();
    let _ = out.write_all(stdout);
    let _ = out.flush();
    let mut err = std::io::stderr().lock();
    let _ = err.write_all(stderr);
    let _ = err.flush();
    EMITTED.store(code, Ordering::SeqCst);
}

/// hooky itself failed, so the handlers' verdict is unknown. On PreToolUse the
/// call is denied with the failure as the reason; elsewhere it goes ahead with
/// a non-blocking error. If the answer was already written, it stands.
pub fn fail(msg: &str) -> ! {
    let event = EVENT.get().map(String::as_str).unwrap_or("");
    let code = if event::fails_closed(event) { 2 } else { 1 };
    emit(b"", format!("hooky: {msg}\n").as_bytes(), code);
    run::kill_running();
    exit(EMITTED.load(Ordering::SeqCst))
}

/// Routes a panic and a signal into the failure path for the event being
/// answered.
pub fn arm() {
    std::panic::set_hook(Box::new(|info| {
        // A guard's panic unwinds to guards::run, which reports that guard as
        // a failed handler.
        if guards::in_guard() {
            return;
        }
        fail(&format!("internal error: {info}"))
    }));
    forward_signals();
}

/// Fails hooky if it has not answered within `budget` seconds.
pub fn watchdog(budget: f64) {
    thread::spawn(move || {
        thread::sleep(Duration::from_secs_f64(budget));
        fail(&format!("no answer within {budget}s"));
    });
}

/// Takes the running handlers down with hooky, then dies of the same signal.
/// Each handler leads its own process group, so a signal sent to hooky or to
/// hooky's group alone would leave them running.
extern "C" fn on_signal(sig: libc::c_int) {
    run::kill_running();
    // SAFETY: signal(2) and raise(3) are async-signal-safe; with the default
    // disposition restored, raise ends the process.
    unsafe {
        libc::signal(sig, libc::SIG_DFL);
        libc::raise(sig);
    }
}

fn forward_signals() {
    for sig in [libc::SIGTERM, libc::SIGINT, libc::SIGHUP] {
        // SAFETY: installs a handler that only calls async-signal-safe
        // functions. A caught signal reverts to the default in exec'd
        // children, so handlers start with their usual dispositions.
        unsafe {
            libc::signal(
                sig,
                on_signal as extern "C" fn(libc::c_int) as libc::sighandler_t,
            );
        }
    }
}
