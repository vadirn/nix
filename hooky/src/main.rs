//! hooky: the one hook entry per event, for Claude Code, Codex and OpenCode.
//!
//! The harness's settings call `hooky [--harness codex] <Event>` with the
//! event JSON on stdin; OpenCode's plugin calls `hooky --harness opencode
//! PreToolUse` the same way. hooky picks the handlers that harness's hooks file
//! lists for the event, runs them in parallel, answers once, and appends one
//! JSONL line to the shared log. `failsafe` says what hooky does when it
//! fails itself.

mod cli;
mod config;
mod dispatch;
mod event;
mod failsafe;
mod guards;
mod harness;
mod install;
mod log;
mod matcher;
mod merge;
mod record;
mod run;
mod select;
mod settings;
mod shell;
mod state;

use std::process::exit;

use cli::Cmd;
use failsafe::fail;

fn main() {
    let args: Vec<String> = std::env::args().skip(1).collect();
    // Know the event before anything can fail, so a broken invocation still
    // fails closed on PreToolUse.
    if let Some(last) = args.last().filter(|a| cli::looks_like_event(a)) {
        failsafe::set_event(last);
    }
    match cli::parse(&args) {
        Ok((paths, harness, Cmd::Hook(event))) => dispatch::run(&paths, harness, &event),
        Ok((paths, harness, Cmd::Settings { bin })) => {
            install::settings_cmd(&paths.config, harness, &bin)
        }
        Ok((paths, harness, Cmd::Install { bin, settings })) => {
            install::install_cmd(&paths.config, harness, &bin, &settings)
        }
        Err(msg) if msg.is_empty() => {
            println!("{}", cli::USAGE);
            exit(0)
        }
        Err(msg) if failsafe::has_event() => fail(&msg),
        Err(msg) => {
            eprintln!("hooky: {msg}\n{}", cli::USAGE);
            exit(1)
        }
    }
}
