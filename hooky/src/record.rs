//! The log line's schema: the fields one event's line carries, and how far
//! its text is cut. `log` lays the finished line on disk, and Hooky Console
//! reads it (`hooky-console/src/record.rs`), every field there optional.
//!
//! The log records tool input, which can carry secrets, so input, reasons and
//! handler output are truncated to the hooks file's `hooky.log` limits.

use chrono::{DateTime, Local, SecondsFormat};
use serde_json::{Value, json};

use crate::config::LogSettings;
use crate::harness::Harness;
use crate::merge::{self, Answer, Response};
use crate::select::Selected;
use crate::state::HandlerId;

/// What one event's line says.
pub struct Line<'a> {
    pub now: DateTime<Local>,
    /// How long hooky took to answer.
    pub ms: u64,
    pub harness: Harness,
    pub event: &'a str,
    pub payload: &'a Value,
    pub resp: &'a Response,
    /// Sync handlers' entries, then async ones'.
    pub handlers: Vec<Value>,
    pub skipped: &'a [HandlerId],
    pub notes: Vec<String>,
    pub limits: &'a LogSettings,
}

/// The line, newline included, ready for `log::append`.
pub fn line(l: Line) -> Vec<u8> {
    let Line {
        now,
        ms,
        harness,
        event,
        payload,
        resp,
        handlers,
        skipped,
        notes,
        limits,
    } = l;
    let mut record = json!({
        "v": 1,
        "ts": now.to_rfc3339_opts(SecondsFormat::Millis, false),
        "harness": harness.name(),
        "event": event,
        "session_id": payload.get("session_id"),
        "cwd": payload.get("cwd"),
        "mode": resp.mode,
        "decision": resp.decision,
        "exit": resp.exit,
        "ms": ms,
        "handlers": handlers,
    });
    if let Some(tool) = payload.get("tool_name") {
        record["tool"] = tool.clone();
    }
    if let Some(text) = input_summary(payload) {
        record["input"] = truncate(&text, limits.max_input_chars).into();
    }
    if !resp.reasons.is_empty() {
        let reasons: Vec<String> = resp
            .reasons
            .iter()
            .map(|r| truncate(r, limits.max_output_chars))
            .collect();
        record["reasons"] = reasons.into();
    }
    if resp.context_chars > 0 {
        record["context_chars"] = resp.context_chars.into();
    }
    if !skipped.is_empty() {
        record["skipped"] = skipped.iter().map(HandlerId::to_json).collect();
    }
    if !notes.is_empty() {
        record["notes"] = notes.into();
    }
    let mut line = record.to_string();
    line.push('\n');
    line.into_bytes()
}

/// A sync handler's entry: what ran, how it ended, and what its answer did.
pub fn sync_handler(event: &str, s: &Selected, a: &Answer, limits: &LogSettings) -> Value {
    let o = a.outcome;
    let effect = merge::normalize(event, a);
    let mut rec = handler_json(s);
    rec["exit"] = json!(o.exit);
    rec["ms"] = o.ms.into();
    if let Some(g) = s.builtin {
        rec["builtin"] = g.name.into();
    }
    if let Some(us) = o.us {
        rec["us"] = us.into();
    }
    rec["outcome"] = effect.summary().into();
    if let Some(sig) = o.signal {
        rec["signal"] = sig.into();
    }
    if o.timed_out {
        rec["timed_out"] = true.into();
    }
    if let Some(e) = &o.spawn_error {
        rec["spawn_error"] = e.as_str().into();
    }
    if effect.context_chars() > 0 {
        rec["context_chars"] = effect.context_chars().into();
    }
    for (key, text) in [("stdout", o.stdout_text()), ("stderr", o.stderr_text())] {
        if !text.is_empty() {
            rec[key] = truncate(&text, limits.max_output_chars).into();
        }
    }
    rec
}

/// An async handler's entry; `spawn_error` says why it never started.
pub fn async_handler(s: &Selected, spawn_error: Option<String>) -> Value {
    let mut rec = handler_json(s);
    rec["async"] = true.into();
    if let Some(e) = spawn_error {
        rec["spawn_error"] = e.into();
    }
    rec
}

fn handler_json(s: &Selected) -> Value {
    json!({"matcher": s.id.matcher, "command": s.id.command})
}

/// Cuts text to `max` characters and says how much it dropped.
fn truncate(s: &str, max: usize) -> String {
    let total = s.chars().count();
    if total <= max {
        return s.to_string();
    }
    let kept: String = s.chars().take(max).collect();
    format!("{kept}…[+{} chars]", total - max)
}

/// The event's input text worth a log line: a Bash command, a file path, a
/// prompt, or else the compact tool input.
fn input_summary(payload: &Value) -> Option<String> {
    if let Some(input) = payload.get("tool_input") {
        for key in ["command", "file_path", "url", "query", "pattern"] {
            if let Some(s) = input.get(key).and_then(Value::as_str) {
                return Some(s.to_string());
            }
        }
        return Some(input.to_string());
    }
    payload
        .get("prompt")
        .and_then(Value::as_str)
        .map(String::from)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn truncation_keeps_the_head_and_counts_the_rest() {
        assert_eq!(truncate("short", 10), "short");
        assert_eq!(truncate("abcdefghij", 4), "abcd…[+6 chars]");
        assert_eq!(truncate("ыыыы", 2), "ыы…[+2 chars]");
    }

    #[test]
    fn input_summary_prefers_the_command() {
        let p = serde_json::json!({"tool_input": {"command": "ls", "description": "list"}});
        assert_eq!(input_summary(&p).as_deref(), Some("ls"));
        let p = serde_json::json!({"prompt": "hi"});
        assert_eq!(input_summary(&p).as_deref(), Some("hi"));
    }
}
