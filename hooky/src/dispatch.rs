//! One hook event, end to end: read it, pick its handlers, run them, answer
//! once, log the line, and give async handlers a moment to take their input.

use std::io::Read;
use std::process::exit;
use std::time::{Duration, Instant};

use chrono::Local;
use serde_json::Value;

use crate::cli::Paths;
use crate::config;
use crate::failsafe::{self, emit, fail};
use crate::harness::Harness;
use crate::merge::{self, Answer};
use crate::run::{self, Outcome};
use crate::select::{self, Selected};
use crate::{guards, log, record, state};

/// How long hooky waits, after answering, for async handlers to take their
/// payload before it exits and closes their stdin.
const ASYNC_FEED_WAIT: Duration = Duration::from_millis(500);

/// Answers the hook event `event` from `harness`, whose JSON arrives on stdin,
/// logs it, and exits with the answer's code.
pub fn run(paths: &Paths, harness: Harness, event: &str) -> ! {
    failsafe::arm();
    let started = Instant::now();
    let now = Local::now();

    let (input, payload) = read_payload();
    let mut notes = Vec::new();
    if let Some(name) = payload.get("hook_event_name").and_then(Value::as_str)
        && name != event
    {
        notes.push(format!("stdin names {name}, the argument names {event}"));
    }

    let cfg = config::load(&paths.config).unwrap_or_else(|e| fail(&format!("hooks file {e}")));
    notes.extend(cfg.notes.iter().cloned());
    let (disabled, note) = state::load(&paths.state);
    notes.extend(note);
    let (selected, skipped) =
        select::handlers(&cfg, event, &payload, &disabled).unwrap_or_else(|e| fail(&e));
    let (asyncs, syncs): (Vec<Selected>, Vec<Selected>) =
        selected.into_iter().partition(|s| s.handler.is_async);

    // Every handler is killed at its own timeout, so overrunning the largest
    // one by a second means hooky itself is stuck.
    let budget = syncs.iter().map(Selected::timeout).fold(0.0, f64::max) + 1.0;
    failsafe::watchdog(budget);

    let mut feeds = Vec::new();
    let mut async_log = Vec::new();
    for s in &asyncs {
        let spawn_error = match run::spawn_async(&s.handler.command, &input) {
            Ok(fed) => {
                feeds.push(fed);
                None
            }
            Err(e) => Some(e),
        };
        async_log.push(record::async_handler(s, spawn_error));
    }

    let outcomes = run_sync(&syncs, &input, &payload);
    let answers: Vec<Answer> = syncs
        .iter()
        .zip(&outcomes)
        .map(|(s, o)| Answer {
            label: &s.handler.command,
            timeout: s.timeout(),
            outcome: o,
        })
        .collect();
    let resp = merge::respond(event, &answers);
    notes.extend(resp.notes.iter().cloned());

    let limits = &cfg.log;
    let mut handlers: Vec<Value> = syncs
        .iter()
        .zip(&answers)
        .map(|(s, a)| record::sync_handler(event, s, a, limits))
        .collect();
    handlers.extend(async_log);
    let line = record::line(record::Line {
        now,
        ms: started.elapsed().as_millis() as u64,
        harness,
        event,
        payload: &payload,
        resp: &resp,
        handlers,
        skipped: &skipped,
        notes,
        limits,
    });

    emit(&resp.stdout, &resp.stderr, resp.exit);

    if let Err(e) = log::append(&paths.log_dir, &line, limits.retention_days, now) {
        // Claude Code never shows stderr from a hook that exits 0, so the note
        // reaches only its debug log; on any other exit, stderr is the reason
        // or notice and stays untouched.
        if resp.exit == 0 {
            eprintln!("hooky: log: {e}");
        }
    }

    let until = Instant::now() + ASYNC_FEED_WAIT;
    for fed in feeds {
        let _ = fed.recv_timeout(until.saturating_duration_since(Instant::now()));
    }
    exit(resp.exit)
}

/// The event JSON from stdin, as bytes for the handlers and parsed for hooky.
fn read_payload() -> (Vec<u8>, Value) {
    let mut input = Vec::new();
    if let Err(e) = std::io::stdin().read_to_end(&mut input) {
        fail(&format!("reading stdin: {e}"));
    }
    let payload: Value =
        serde_json::from_slice(&input).unwrap_or_else(|e| fail(&format!("stdin is not JSON: {e}")));
    (input, payload)
}

/// Runs the sync handlers and returns one outcome per handler, in `syncs`
/// order.
fn run_sync(syncs: &[Selected], input: &[u8], payload: &Value) -> Vec<Outcome> {
    // Processes start first; the in-process guards answer while they run, on
    // one shared parse of the command.
    let jobs: Vec<(String, f64)> = syncs
        .iter()
        .filter(|s| s.builtin.is_none())
        .map(|s| (s.handler.command.clone(), s.timeout()))
        .collect();
    let ctx = guards::Ctx::new(payload);
    let (external, builtin) = run::run_all_with(&jobs, input, || {
        syncs
            .iter()
            .filter_map(|s| s.builtin)
            .map(|g| guards::run(g, &ctx))
            .collect::<Vec<_>>()
    });
    let (mut external, mut builtin) = (external.into_iter(), builtin.into_iter());
    syncs
        .iter()
        .map(|s| match s.builtin {
            Some(_) => builtin.next(),
            None => external.next(),
        })
        .map(|o| o.expect("one outcome per handler"))
        .collect()
}
