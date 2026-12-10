//! The hooks file hooky reads.
//!
//! The hooks file is Claude Code's own `{"hooks": {...}}` shape, so pasting its
//! entries back into settings.json undoes hooky, and a whole settings.json
//! loads as one: hooky ignores every top-level key except `hooks` and `hooky`.

use std::path::Path;

use serde_json::{Map, Value, json};

use crate::event::{self, MatchOn};
use crate::guards;
use crate::harness::Harness;
use crate::matcher::Matcher;

#[derive(Debug, Clone)]
pub struct Config {
    /// Events in file order, each with its matcher groups in file order.
    pub events: Vec<(String, Vec<Group>)>,
    pub log: LogSettings,
    /// `hooky.builtins`: handler command → in-process guard name.
    pub builtins: Vec<(String, String)>,
    /// Problems worth a log note that do not stop hooky.
    pub notes: Vec<String>,
}

#[derive(Debug, Clone)]
pub struct Group {
    /// The matcher as written; empty when the group sets none.
    pub matcher: String,
    pub handlers: Vec<Handler>,
}

#[derive(Debug, Clone, PartialEq)]
pub struct Handler {
    pub command: String,
    /// Seconds, as written; `None` takes the event's default.
    pub timeout: Option<f64>,
    pub is_async: bool,
}

#[derive(Debug, Clone, PartialEq)]
pub struct LogSettings {
    /// Day files older than this many days are deleted. 0 keeps them all.
    pub retention_days: u32,
    /// Longest tool input or prompt text a log line keeps.
    pub max_input_chars: usize,
    /// Longest stdout or stderr per handler a log line keeps.
    pub max_output_chars: usize,
}

impl Default for LogSettings {
    fn default() -> Self {
        LogSettings {
            retention_days: 30,
            max_input_chars: 500,
            max_output_chars: 2000,
        }
    }
}

pub fn load(path: &Path) -> Result<Config, String> {
    let text = std::fs::read_to_string(path).map_err(|e| format!("{}: {e}", path.display()))?;
    parse(&text).map_err(|e| format!("{}: {e}", path.display()))
}

pub fn parse(text: &str) -> Result<Config, String> {
    let root: Value = serde_json::from_str(text).map_err(|e| format!("not JSON: {e}"))?;
    let root = root.as_object().ok_or("the top level is not an object")?;
    let mut events = Vec::new();
    if let Some(hooks) = root.get("hooks") {
        let hooks = hooks.as_object().ok_or("`hooks` is not an object")?;
        for (name, groups) in hooks {
            let groups = groups
                .as_array()
                .ok_or_else(|| format!("hooks.{name} is not an array"))?;
            let groups = groups
                .iter()
                .enumerate()
                .map(|(i, g)| parse_group(g, &format!("hooks.{name}[{i}]")))
                .collect::<Result<Vec<_>, _>>()?;
            events.push((name.clone(), groups));
        }
    }
    let log = match root.get("hooky").and_then(|r| r.get("log")) {
        None => LogSettings::default(),
        Some(v) => parse_log(v)?,
    };
    let mut builtins = Vec::new();
    let mut notes = Vec::new();
    if let Some(map) = root.get("hooky").and_then(|r| r.get("builtins")) {
        let map = map.as_object().ok_or("hooky.builtins is not an object")?;
        for (command, name) in map {
            let name = name.as_str().ok_or_else(|| {
                format!("hooky.builtins: the value for `{command}` is not a string")
            })?;
            // A guard this binary lacks runs as its command: a hooks file
            // newer than the binary degrades to the script it names.
            if guards::lookup(name).is_none() {
                notes.push(format!(
                    "hooky.builtins: no guard named `{name}`; running `{command}` instead"
                ));
            }
            builtins.push((command.clone(), name.to_string()));
        }
    }
    Ok(Config {
        events,
        log,
        builtins,
        notes,
    })
}

fn parse_group(v: &Value, at: &str) -> Result<Group, String> {
    let obj = v
        .as_object()
        .ok_or_else(|| format!("{at} is not an object"))?;
    let mut matcher = String::new();
    let mut handlers = None;
    for (key, value) in obj {
        match key.as_str() {
            "matcher" => {
                matcher = value
                    .as_str()
                    .ok_or_else(|| format!("{at}.matcher is not a string"))?
                    .to_string();
            }
            "hooks" => {
                let list = value
                    .as_array()
                    .ok_or_else(|| format!("{at}.hooks is not an array"))?;
                handlers = Some(
                    list.iter()
                        .enumerate()
                        .map(|(i, h)| parse_handler(h, &format!("{at}.hooks[{i}]")))
                        .collect::<Result<Vec<_>, _>>()?,
                );
            }
            other => return Err(format!("{at}: hooky does not support the field `{other}`")),
        }
    }
    let handlers = handlers.ok_or_else(|| format!("{at} has no `hooks` list"))?;
    Ok(Group { matcher, handlers })
}

/// Fields hooky honours, and fields that change nothing for it. Any other field
/// is refused: running a handler without the filter or failure rule its entry
/// asks for would change what the entry does.
fn parse_handler(v: &Value, at: &str) -> Result<Handler, String> {
    let obj = v
        .as_object()
        .ok_or_else(|| format!("{at} is not an object"))?;
    let mut command = None;
    let mut timeout = None;
    let mut is_async = false;
    for (key, value) in obj {
        match key.as_str() {
            "type" => {
                if value.as_str() != Some("command") {
                    return Err(format!(
                        "{at}: hooky runs only `type: \"command\"` handlers"
                    ));
                }
            }
            "command" => {
                let c = value
                    .as_str()
                    .ok_or_else(|| format!("{at}.command is not a string"))?;
                if c.trim().is_empty() {
                    return Err(format!("{at}.command is empty"));
                }
                command = Some(c.to_string());
            }
            "timeout" => {
                let t = value
                    .as_f64()
                    .filter(|t| *t > 0.0)
                    .ok_or_else(|| format!("{at}.timeout is not a positive number"))?;
                timeout = Some(t);
            }
            "async" => {
                is_async = value
                    .as_bool()
                    .ok_or_else(|| format!("{at}.async is not a boolean"))?;
            }
            "shell" => {
                if value.as_str() != Some("bash") {
                    return Err(format!(
                        "{at}: hooky runs commands only with `shell: \"bash\"`"
                    ));
                }
            }
            // A spinner label, and a field Claude Code ignores outside skills.
            "statusMessage" | "once" => {}
            other => return Err(format!("{at}: hooky does not support the field `{other}`")),
        }
    }
    if !obj.contains_key("type") {
        return Err(format!("{at} has no `type`"));
    }
    let command = command.ok_or_else(|| format!("{at} has no `command`"))?;
    Ok(Handler {
        command,
        timeout,
        is_async,
    })
}

fn parse_log(v: &Value) -> Result<LogSettings, String> {
    let obj = v.as_object().ok_or("hooky.log is not an object")?;
    let mut s = LogSettings::default();
    for (key, value) in obj {
        let n = value
            .as_u64()
            .ok_or_else(|| format!("hooky.log.{key} is not a whole number"))?;
        match key.as_str() {
            "retention_days" => s.retention_days = n as u32,
            "max_input_chars" => s.max_input_chars = n as usize,
            "max_output_chars" => s.max_output_chars = n as usize,
            other => return Err(format!("hooky.log: unknown field `{other}`")),
        }
    }
    Ok(s)
}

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
pub fn settings_block(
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

/// A whole settings file, hooks and all, as the tests load it.
#[cfg(test)]
pub const SAMPLE: &str = r#"{
      "permissions": {"allow": ["Read"]},
      "hooks": {
        "PreToolUse": [
          {"matcher": "Bash", "hooks": [
            {"type": "command", "command": "guard-a"},
            {"type": "command", "command": "guard-b", "timeout": 120}
          ]},
          {"matcher": "Read", "hooks": [{"type": "command", "command": "read-guard"}]},
          {"matcher": "^(WebSearch|WebFetch)$", "hooks": [{"type": "command", "command": "web"}]},
          {"matcher": "^Bash$", "hooks": [
            {"type": "command", "command": "guard-a"},
            {"type": "command", "command": "late", "timeout": 30}
          ]}
        ],
        "Stop": [{"hooks": [
          {"type": "command", "command": "sound", "timeout": 5, "async": true},
          {"type": "command", "command": "verify", "timeout": 120}
        ]}],
        "Notification": [{"hooks": [{"type": "command", "command": "sound", "async": true}]}]
      }
    }"#;

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_whole_settings_file_loads() {
        let cfg = parse(SAMPLE).unwrap();
        assert_eq!(cfg.events.len(), 3);
        assert_eq!(cfg.log, LogSettings::default());
    }

    #[test]
    fn unsupported_fields_are_refused() {
        for (field, value) in [
            ("if", r#""Bash(git *)""#),
            ("args", "[]"),
            ("asyncRewake", "true"),
            ("onFailure", r#""block""#),
        ] {
            let text = format!(
                r#"{{"hooks": {{"PreToolUse": [{{"hooks": [{{"type": "command", "command": "x", "{field}": {value}}}]}}]}}}}"#
            );
            let err = parse(&text).unwrap_err();
            assert!(err.contains(field), "{err}");
        }
        let prompt = r#"{"hooks": {"Stop": [{"hooks": [{"type": "prompt", "prompt": "x"}]}]}}"#;
        assert!(parse(prompt).unwrap_err().contains("command"));
    }

    #[test]
    fn log_settings_come_from_the_hooky_key() {
        let cfg =
            parse(r#"{"hooky": {"log": {"retention_days": 7, "max_input_chars": 80}}}"#).unwrap();
        assert_eq!(cfg.log.retention_days, 7);
        assert_eq!(cfg.log.max_input_chars, 80);
        assert_eq!(cfg.log.max_output_chars, 2000);
    }

    #[test]
    fn settings_block_hands_each_event_to_hooky() {
        let cfg = parse(SAMPLE).unwrap();
        assert_eq!(shell_word("~/.local/bin/hooky"), "~/.local/bin/hooky");
        assert_eq!(shell_word("~/my tools/hooky"), "~/'my tools/hooky'");
        assert_eq!(shell_word("/opt/it's/hooky"), r"'/opt/it'\''s/hooky'");
        let (block, warnings) = settings_block(&cfg, "/bin/hooky", Harness::Claude).unwrap();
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
        let (block, warnings) = settings_block(&cfg, "hooky", Harness::Claude).unwrap();
        assert!(block["hooks"]["PreToolUse"][0].get("matcher").is_none());
        assert_eq!(warnings.len(), 1);
    }
}
