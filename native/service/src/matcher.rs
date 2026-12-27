use super::*;
use aho_corasick::AhoCorasick;
type Field = (String, u32, u32, usize);
pub struct Matcher {
    patterns: Vec<String>,
    points: Vec<u32>,
    machine: AhoCorasick,
    ascii: bool,
    literal: bool,
}
impl Matcher {
    pub fn new(terms: Vec<(String, u32)>) -> Result<Self> {
        let (patterns, points): (Vec<_>, Vec<_>) = terms.into_iter().unzip();
        if patterns.is_empty() || patterns.iter().any(String::is_empty) {
            return Err(anyhow!("空关键词"));
        }
        let ascii = patterns.iter().all(|p| {
            p.chars()
                .all(|c| c.is_ascii() || ('\u{3400}'..='\u{9fff}').contains(&c))
        });
        let literal = ascii
            && patterns
                .iter()
                .all(|p| !p.bytes().any(|b| b.is_ascii_alphabetic()));
        let machine = AhoCorasick::builder()
            .ascii_case_insensitive(ascii && !literal)
            .build(&patterns)
            .map_err(|e| anyhow!(e.to_string()))?;
        Ok(Self {
            patterns,
            points,
            machine,
            ascii,
            literal,
        })
    }
    pub fn score_fields(&self, fields: &[Field]) -> (u64, usize, String) {
        let mut best = (0, 0);
        let (mut total, mut field, mut pos) = (0, 0, 0);
        let mut found = vec![None; self.patterns.len()];
        for (i, (value, weight, hits, offset)) in fields.iter().enumerate() {
            let (weight, hits, offset) = (*weight, *hits, *offset);
            if value.is_empty() {
                continue;
            }
            // Unicode lowercase can expand dotted I and map the Kelvin sign to ASCII.
            let lower =
                if !self.ascii || value.contains('İ') || (!self.literal && value.contains('K')) {
                    std::borrow::Cow::Owned(value.to_lowercase())
                } else {
                    std::borrow::Cow::Borrowed(value.as_str())
                };
            found.fill(None);
            if self.literal && self.patterns.len() <= 4 {
                for (j, pat) in self.patterns.iter().enumerate() {
                    found[j] = lower.find(pat);
                }
            } else {
                let mut left = found.len();
                for m in self.machine.find_overlapping_iter(lower.as_bytes()) {
                    let slot = &mut found[m.pattern().as_usize()];
                    if slot.is_none() {
                        *slot = Some(m.start());
                        left -= 1;
                        if left == 0 {
                            break;
                        }
                    }
                }
            }
            let mut points = 6 * u64::from(hits);
            let mut winner = (0, 0);
            for (entry, &priority) in found.iter().zip(&self.points) {
                if let Some(at) = entry {
                    points += u64::from(priority);
                    if priority > winner.0 {
                        winner = (priority, *at);
                    }
                }
            }
            let score = points * u64::from(weight);
            total += score;
            if (hits, score) > best {
                best = (hits, score);
                field = i;
                pos = if hits > 0 {
                    offset
                } else {
                    lower[..winner.1].chars().count()
                };
            }
        }
        let excerpt = if total == 0 {
            String::new()
        } else {
            let start = pos.saturating_sub(45);
            fields[field]
                .0
                .chars()
                .skip(start)
                .take(pos - start + 115)
                .collect()
        };
        (total, field, excerpt)
    }
}
