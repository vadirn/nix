//! The handlers one event runs: the groups whose matcher accepts the event's
//! input, less those `state.json` switched off, each command once, bound to
//! its in-process guard when `hooky.builtins` names one.

use serde_json::Value;

use crate::config::{Config, Handler};
use crate::event::{self, MatchOn};
use crate::guards::{self, Guard};
use crate::matcher::Matcher;
use crate::state::{Disabled, HandlerId};

#[derive(Debug, Clone)]
pub struct Selected {
    pub id: HandlerId,
    pub handler: Handler,
    /// The guard that answers in-process instead of the command.
    pub builtin: Option<&'static Guard>,
}

impl Selected {
    pub fn timeout(&self) -> f64 {
        self.handler
            .timeout
            .unwrap_or_else(|| event::default_timeout(&self.id.event))
    }
}

/// The handlers Claude Code would run for this event, and the ones state.json
/// switched off. Identical commands run once, as Claude Code runs them once.
pub fn handlers(
    cfg: &Config,
    event: &str,
    input: &Value,
    disabled: &Disabled,
) -> Result<(Vec<Selected>, Vec<HandlerId>), String> {
    let Some((_, groups)) = cfg.events.iter().find(|(name, _)| name == event) else {
        return Ok((Vec::new(), Vec::new()));
    };
    let target = match event::match_on(event) {
        MatchOn::Field(f) => Some(input.get(f).and_then(Value::as_str).unwrap_or("")),
        MatchOn::Ignored => None,
        MatchOn::Unknown => {
            if let Some(g) = groups
                .iter()
                .find(|g| !matches!(g.matcher.as_str(), "" | "*"))
            {
                return Err(format!(
                    "hooky does not know which input field {event} matchers test, so it cannot apply `{}`",
                    g.matcher
                ));
            }
            None
        }
    };
    let mut selected: Vec<Selected> = Vec::new();
    let mut skipped = Vec::new();
    for group in groups {
        if let Some(value) = target
            && !Matcher::compile(&group.matcher, event)?.matches(value)
        {
            continue;
        }
        for handler in &group.handlers {
            let id = HandlerId {
                event: event.to_string(),
                matcher: group.matcher.clone(),
                command: handler.command.clone(),
            };
            if disabled.contains(&id) {
                skipped.push(id);
                continue;
            }
            let duplicate = selected.iter().any(|s| {
                s.handler.command == handler.command && s.handler.is_async == handler.is_async
            });
            if !duplicate {
                // An async handler's answer is dropped, so it stays a process.
                let builtin = (!handler.is_async)
                    .then(|| cfg.builtins.iter().find(|(c, _)| *c == handler.command))
                    .flatten()
                    .and_then(|(_, name)| guards::lookup(name));
                selected.push(Selected {
                    id,
                    handler: handler.clone(),
                    builtin,
                });
            }
        }
    }
    Ok((selected, skipped))
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::config::{SAMPLE, parse};
    use crate::state;
    use serde_json::json;

    fn pre(tool: &str) -> Value {
        json!({"hook_event_name": "PreToolUse", "tool_name": tool})
    }

    fn commands(sel: &[Selected]) -> Vec<&str> {
        sel.iter().map(|s| s.handler.command.as_str()).collect()
    }

    #[test]
    fn bash_runs_both_bash_groups_once_per_command() {
        let cfg = parse(SAMPLE).unwrap();
        let (sel, skipped) =
            handlers(&cfg, "PreToolUse", &pre("Bash"), &Disabled::default()).unwrap();
        assert_eq!(commands(&sel), ["guard-a", "guard-b", "late"]);
        assert!(skipped.is_empty());
        let (sel, _) =
            handlers(&cfg, "PreToolUse", &pre("WebFetch"), &Disabled::default()).unwrap();
        assert_eq!(commands(&sel), ["web"]);
        let (sel, _) = handlers(&cfg, "PreToolUse", &pre("Edit"), &Disabled::default()).unwrap();
        assert!(sel.is_empty());
    }

    #[test]
    fn events_without_matcher_support_run_every_group() {
        let cfg = parse(SAMPLE).unwrap();
        let input = json!({"hook_event_name": "Stop"});
        let (sel, _) = handlers(&cfg, "Stop", &input, &Disabled::default()).unwrap();
        assert_eq!(commands(&sel), ["sound", "verify"]);
        assert!(sel[0].handler.is_async);
    }

    #[test]
    fn state_switches_a_handler_off_by_event_matcher_and_command() {
        let cfg = parse(SAMPLE).unwrap();
        let disabled = state::parse(
            r#"{"disabled": [{"event": "PreToolUse", "matcher": "Bash", "command": "guard-b"}]}"#,
        )
        .unwrap();
        let (sel, skipped) = handlers(&cfg, "PreToolUse", &pre("Bash"), &disabled).unwrap();
        assert_eq!(commands(&sel), ["guard-a", "late"]);
        assert_eq!(skipped.len(), 1);
        assert_eq!(skipped[0].command, "guard-b");
    }

    #[test]
    fn a_matcher_on_an_event_hooky_cannot_match_is_refused() {
        let cfg = parse(r#"{"hooks": {"Elicitation": [{"matcher": "srv", "hooks": [{"type": "command", "command": "x"}]}]}}"#)
            .unwrap();
        let err = handlers(&cfg, "Elicitation", &json!({}), &Disabled::default()).unwrap_err();
        assert!(err.contains("Elicitation"));
    }
}
