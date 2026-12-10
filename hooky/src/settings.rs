//! The entry hooky puts in a harness's settings: one hook per event that hands
//! the event to hooky, with the matcher, timeout and failure rule that let the
//! harness start hooky only when a handler can run, and wait for its answer.
//! `calls_hooky` tells such an entry from any other hook, so the command it
//! writes and the one install recognises stay in one place.

use serde_json::{Map, Value, json};

use crate::config::{Config, Group, Handler};
use crate::event::{self, MatchOn};
use crate::harness::Harness;
use crate::matcher::Matcher;

/// The `hooks` block that hands every configured event to hooky: one entry
/// per event, calling `<bin> <Event>`, or `<bin> --harness codex <Event>` in
/// Codex's settings.
///
/// - **matcher**: on events with matcher support, the union of the groups'
///   names. Claude Code then starts hooky only when some handler can match,
///   and keeps its own Bash-matcher handling of Monitor commands. A group that
///   matches all, or whose regex is not a plain list, drops the matcher.
/// - **timeout**: the largest handler timeout plus a 2-second margin, so hooky
///   kills a slow handler and answers before Claude Code kills hooky.
/// - **async**: set when every handler of the event is async.
pub fn block(
    cfg: &Config,
    bin: &str,
    harness: Harness,
) -> Result<(Value, Vec<String>), String> {
    let mut hooks = Map::new();
    let mut warnings = Vec::new();
    let bin = match harness.flag() {
        Some(flag) => format!("{} {flag}", shell_word(bin)),
        None => shell_word(bin),
    };
    for (event, groups) in &cfg.events {
        let handlers: Vec<&Handler> = groups.iter().flat_map(|g| &g.handlers).collect();
        if handlers.is_empty() {
            continue;
        }
        let mut entry = Map::new();
        if let MatchOn::Field(_) | MatchOn::Unknown = event::match_on(event) {
            match union_matcher(groups, event)? {
                Some(m) => {
                    entry.insert("matcher".into(), Value::String(m));
                }
                None => {
                    if groups
                        .iter()
                        .any(|g| !matches!(g.matcher.as_str(), "" | "*"))
                    {
                        warnings.push(format!(
                            "{event}: a matcher is not a plain list of names, so hooky runs on every {event}"
                        ));
                    }
                }
            }
        }
        let mut hook = Map::new();
        hook.insert("type".into(), "command".into());
        hook.insert("command".into(), Value::String(format!("{bin} {event}")));
        let sync_max = handlers
            .iter()
            .filter(|h| !h.is_async)
            .map(|h| h.timeout.unwrap_or_else(|| event::default_timeout(event)))
            .fold(None, |acc: Option<f64>, t| {
                Some(acc.map_or(t, |a| a.max(t)))
            });
        match sync_max {
            Some(t) => {
                hook.insert("timeout".into(), json!(t.ceil() as u64 + 2));
                // hooky itself fails closed on these events; onFailure covers
                // the one case it cannot, a hooky that never starts. Claude
                // Code before 2.1.295 ignores the field; Codex has none.
                if event::fails_closed(event) && harness.blocks_on_failure() {
                    hook.insert("onFailure".into(), "block".into());
                }
            }
            None => {
                hook.insert("async".into(), Value::Bool(true));
            }
        }
        entry.insert("hooks".into(), Value::Array(vec![Value::Object(hook)]));
        hooks.insert(event.clone(), Value::Array(vec![Value::Object(entry)]));
    }
    Ok((json!({ "hooks": hooks }), warnings))
}

fn union_matcher(groups: &[Group], event: &str) -> Result<Option<String>, String> {
    let mut names: Vec<String> = Vec::new();
    for g in groups {
        let m = Matcher::compile(&g.matcher, event)?;
        let Some(list) = m.names(&g.matcher) else {
            return Ok(None);
        };
        for n in list {
            if !names.contains(&n) {
                names.push(n);
            }
        }
    }
    Ok((!names.is_empty()).then(|| names.join("|")))
}

/// Single-quotes a path for the shell unless every character is safe bare.
/// A leading `~/` stays bare so the shell still expands it, as it does for the
/// `~/.claude/hooks/...` commands already in settings.json.
fn shell_word(s: &str) -> String {
    let (tilde, rest) = match s.strip_prefix("~/") {
        Some(rest) => ("~/", rest),
        None => ("", s),
    };
    if rest
        .chars()
        .all(|c| c.is_ascii_alphanumeric() || "/._-+".contains(c))
    {
        s.to_string()
    } else {
        format!("{tilde}'{}'", rest.replace('\'', r"'\''"))
    }
}

/// Whether `cmd` is an entry hooky generates for `event`: one shell word
/// naming a file called `hooky`, an optional `--harness NAME`, then the
/// event. A command that runs hooky through another program is not one.
pub fn calls_hooky(cmd: &str, event: &str) -> bool {
    let Some(mut rest) = cmd.strip_suffix(event).and_then(|r| r.strip_suffix(' ')) else {
        return false;
    };
    if let Some((head, name)) = rest.rsplit_once(" --harness ")
        && !name.contains(' ')
    {
        rest = head;
    }
    let one_word = !rest.contains(char::is_whitespace)
        || ((rest.starts_with('\'') || rest.starts_with("~/'")) && rest.ends_with('\''));
    let bin = rest.trim_end_matches('\'');
    one_word && (bin == "hooky" || bin.ends_with("/hooky"))
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::config::{SAMPLE, parse};

    #[test]
    fn settings_block_hands_each_event_to_hooky() {
        let cfg = parse(SAMPLE).unwrap();
        assert_eq!(shell_word("~/.local/bin/hooky"), "~/.local/bin/hooky");
        assert_eq!(shell_word("~/my tools/hooky"), "~/'my tools/hooky'");
        assert_eq!(shell_word("/opt/it's/hooky"), r"'/opt/it'\''s/hooky'");
        let (block, warnings) = block(&cfg, "/bin/hooky", Harness::Claude).unwrap();
        assert!(warnings.is_empty());
        assert_eq!(
            block,
            json!({"hooks": {
                "PreToolUse": [{"matcher": "Bash|Read|WebSearch|WebFetch", "hooks": [
                    {"type": "command", "command": "/bin/hooky PreToolUse", "timeout": 602,
                        "onFailure": "block"}
                ]}],
                "Stop": [{"hooks": [
                    {"type": "command", "command": "/bin/hooky Stop", "timeout": 122}
                ]}],
                "Notification": [{"hooks": [
                    {"type": "command", "command": "/bin/hooky Notification", "async": true}
                ]}]
            }})
        );
    }

    #[test]
    fn a_regex_matcher_that_is_not_a_list_drops_the_union() {
        let cfg = parse(
            r#"{"hooks": {"PreToolUse": [
            {"matcher": "Bash", "hooks": [{"type": "command", "command": "a"}]},
            {"matcher": "mcp__.*", "hooks": [{"type": "command", "command": "b"}]}
        ]}}"#,
        )
        .unwrap();
        let (block, warnings) = block(&cfg, "hooky", Harness::Claude).unwrap();
        assert!(block["hooks"]["PreToolUse"][0].get("matcher").is_none());
        assert_eq!(warnings.len(), 1);
    }

    #[test]
    fn hooky_commands_are_told_from_others() {
        assert!(calls_hooky("~/.local/bin/hooky PreToolUse", "PreToolUse"));
        assert!(calls_hooky("/opt/hooky --harness codex Stop", "Stop"));
        assert!(calls_hooky("~/'my apps/hooky' Stop", "Stop"));
        assert!(calls_hooky("hooky Stop", "Stop"));
        assert!(!calls_hooky("/opt/hooky Stop", "PreToolUse"));
        assert!(!calls_hooky("bash ~/.claude/hooks/router Stop", "Stop"));
        assert!(!calls_hooky(
            "~/.local/bin/trinket-git-message",
            "PreToolUse"
        ));
        assert!(!calls_hooky("python3 /opt/hooky Stop", "Stop"));
    }

    #[test]
    fn install_recognises_every_command_the_block_writes() {
        let cfg = parse(SAMPLE).unwrap();
        for harness in [Harness::Claude, Harness::Codex, Harness::Opencode] {
            for bin in ["/bin/hooky", "~/my tools/hooky", "/opt/it's/hooky"] {
                let (block, _) = block(&cfg, bin, harness).unwrap();
                for (event, entries) in block["hooks"].as_object().unwrap() {
                    let cmd = entries[0]["hooks"][0]["command"].as_str().unwrap();
                    assert!(calls_hooky(cmd, event), "{cmd}");
                }
            }
        }
    }
}
