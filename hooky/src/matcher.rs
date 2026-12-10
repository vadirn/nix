//! Claude Code's matcher grammar: how a group's `matcher` string reads as
//! match-all, an exact list of names, or an unanchored regex. Selection tests a
//! value against it; the settings block reads its names back as a list.

use regex::Regex;

use crate::event;

/// Whether the matcher as written matches everything: empty, or `*`.
pub fn is_all(matcher: &str) -> bool {
    matcher.is_empty() || matcher == "*"
}

/// A matcher compiled by Claude Code's rules: match-all, an exact list, or an
/// unanchored regex.
#[derive(Debug)]
pub enum Matcher {
    All,
    Exact(Vec<String>),
    Regex(Regex),
}

impl Matcher {
    pub fn compile(matcher: &str, event: &str) -> Result<Matcher, String> {
        if is_all(matcher) {
            return Ok(Matcher::All);
        }
        let narrow = event::narrow_exact(event);
        let exact = matcher.chars().all(|c| {
            c.is_ascii_alphanumeric()
                || c == '_'
                || c == '|'
                || (!narrow && matches!(c, '-' | ' ' | ','))
        });
        if exact {
            let names = matcher
                .split(|c| c == '|' || (!narrow && c == ','))
                .map(str::trim)
                .filter(|s| !s.is_empty())
                .map(String::from)
                .collect();
            return Ok(Matcher::Exact(names));
        }
        Regex::new(matcher)
            .map(Matcher::Regex)
            .map_err(|e| format!("matcher `{matcher}` on {event}: {e}"))
    }

    pub fn matches(&self, value: &str) -> bool {
        match self {
            Matcher::All => true,
            Matcher::Exact(names) => names.iter().any(|n| n == value),
            Matcher::Regex(re) => re.is_match(value),
        }
    }

    /// The exact names this matcher accepts, when it accepts a finite list.
    /// An anchored alternation of plain names such as `^(Write|Edit)$` counts.
    pub fn names(&self, written: &str) -> Option<Vec<String>> {
        match self {
            Matcher::All => None,
            Matcher::Exact(names) => Some(names.clone()),
            Matcher::Regex(_) => {
                let inner = written.strip_prefix('^')?.strip_suffix('$')?;
                let inner = inner
                    .strip_prefix('(')
                    .and_then(|s| s.strip_suffix(')'))
                    .unwrap_or(inner);
                let plain = !inner.is_empty()
                    && inner
                        .chars()
                        .all(|c| c.is_ascii_alphanumeric() || c == '_' || c == '|');
                plain.then(|| {
                    inner
                        .split('|')
                        .filter(|s| !s.is_empty())
                        .map(String::from)
                        .collect()
                })
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn matchers_follow_claude_codes_three_forms() {
        let m = |s| Matcher::compile(s, "PreToolUse").unwrap();
        assert!(m("").matches("Anything"));
        assert!(m("*").matches("Anything"));
        assert!(m("Bash").matches("Bash"));
        assert!(!m("Bash").matches("BashOutput"));
        assert!(m("Edit|Write").matches("Write"));
        assert!(m("Edit, Write").matches("Write"));
        // Unanchored regex: `Edit.*` also matches NotebookEdit.
        assert!(m("Edit.*").matches("NotebookEdit"));
        assert!(m("^Bash$").matches("Bash"));
        assert!(!m("^Bash$").matches("BashOutput"));
        // On FileChanged a hyphen sends the matcher down the regex path.
        let f = Matcher::compile("a-b", "FileChanged").unwrap();
        assert!(matches!(f, Matcher::Regex(_)));
    }
}
