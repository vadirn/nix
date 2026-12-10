//! `state.json`, the toggles file: the handlers switched off, each named by
//! its `HandlerId`. Hooky Console writes it; hooky reads it on every event and
//! never lets a broken one take the guards down.

use std::collections::HashSet;
use std::path::Path;

use serde_json::{Value, json};

/// A handler's identity: the Handlers view and `state.json` name it by event,
/// matcher and command, since one command can serve several events.
#[derive(Debug, Clone, PartialEq, Eq, Hash)]
pub struct HandlerId {
    pub event: String,
    pub matcher: String,
    pub command: String,
}

impl HandlerId {
    pub fn to_json(&self) -> Value {
        json!({"event": self.event, "matcher": self.matcher, "command": self.command})
    }
}

/// Handlers switched off by `state.json`, which the future Rune app owns.
#[derive(Debug, Default)]
pub struct Disabled(HashSet<HandlerId>);

impl Disabled {
    pub fn contains(&self, id: &HandlerId) -> bool {
        self.0.contains(id)
    }
}

/// Reads `{"disabled": [{"event", "matcher", "command"}]}`. A missing file
/// disables nothing. So does a corrupt one, which also returns a note for the
/// log: a broken state file must not take the guards down with it.
pub fn load(path: &Path) -> (Disabled, Option<String>) {
    let text = match std::fs::read_to_string(path) {
        Ok(t) => t,
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => return (Disabled::default(), None),
        Err(e) => {
            return (
                Disabled::default(),
                Some(format!("state {}: {e}", path.display())),
            );
        }
    };
    match parse(&text) {
        Ok(d) => (d, None),
        Err(e) => (
            Disabled::default(),
            Some(format!("state {}: {e}; nothing disabled", path.display())),
        ),
    }
}

pub fn parse(text: &str) -> Result<Disabled, String> {
    let root: Value = serde_json::from_str(text).map_err(|e| format!("not JSON: {e}"))?;
    let mut set = HashSet::new();
    let Some(list) = root.get("disabled") else {
        return Ok(Disabled(set));
    };
    for entry in list.as_array().ok_or("`disabled` is not an array")? {
        let field = |k: &str| {
            entry
                .get(k)
                .and_then(Value::as_str)
                .map(String::from)
                .ok_or_else(|| format!("a `disabled` entry has no string `{k}`"))
        };
        set.insert(HandlerId {
            event: field("event")?,
            matcher: entry
                .get("matcher")
                .and_then(Value::as_str)
                .unwrap_or("")
                .to_string(),
            command: field("command")?,
        });
    }
    Ok(Disabled(set))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_corrupt_state_file_disables_nothing_and_says_so() {
        let dir = std::env::temp_dir().join(format!("hooky-state-{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        let path = dir.join("state.json");
        std::fs::write(&path, "{not json").unwrap();
        let (d, note) = load(&path);
        assert!(d.0.is_empty());
        assert!(note.unwrap().contains("nothing disabled"));
        let (d, note) = load(&dir.join("missing.json"));
        assert!(d.0.is_empty() && note.is_none());
        std::fs::remove_dir_all(&dir).unwrap();
    }
}
