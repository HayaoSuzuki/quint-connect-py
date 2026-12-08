mod json;

use self::json::{Document, Node, NodeId};
use crate::value::{Value, with_stack};
use std::collections::BTreeMap;

#[derive(Clone, Debug)]
pub struct Selection {
    pub action_path: Vec<String>,
    /// None selects operation-only replay and leaves expected values undecoded.
    pub state_path: Option<Vec<String>>,
}

impl Default for Selection {
    fn default() -> Self {
        Self {
            action_path: Vec::new(),
            state_path: Some(Vec::new()),
        }
    }
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Action {
    pub name: String,
    pub arguments: BTreeMap<String, Value>,
}

#[derive(Debug, PartialEq, Eq)]
pub struct TraceStep {
    pub action: Action,
    pub expected: Option<Value>,
}

#[derive(Debug, PartialEq, Eq)]
pub enum ItfError {
    Empty,
    Invalid {
        step: Option<usize>,
        cause: &'static str,
    },
}

/// Decode an entire trace before a driver is allowed to perform an operation.
pub fn decode_trace(bytes: &[u8], selection: &Selection) -> Result<Vec<TraceStep>, ItfError> {
    let invalid = |cause| ItfError::Invalid { step: None, cause };
    let text = std::str::from_utf8(bytes).map_err(|_| invalid("invalid UTF-8"))?;
    let doc = Document::parse(text).map_err(|error| match error {
        json::ParseError::Syntax => invalid("invalid JSON"),
        json::ParseError::Duplicate => invalid("invalid JSON tree"),
    })?;
    let envelope = doc
        .object(doc.root)
        .filter(|fields| !fields.contains_key("loop"))
        .ok_or_else(|| invalid("invalid ITF envelope"))?;
    let vars = envelope
        .get("vars")
        .and_then(|&id| doc.array(id))
        .ok_or_else(|| invalid("invalid ITF envelope"))?;
    let vars = vars
        .iter()
        .map(|&id| doc.text(id))
        .collect::<Option<Vec<_>>>()
        .ok_or_else(|| invalid("invalid ITF envelope"))?;
    let states = envelope
        .get("states")
        .and_then(|&id| doc.array(id))
        .ok_or_else(|| invalid("invalid ITF envelope"))?;
    if states.is_empty() {
        return Err(ItfError::Empty);
    }
    states
        .iter()
        .enumerate()
        .map(|(index, &id)| {
            decode_step(&doc, id, &vars, selection).map_err(|cause| ItfError::Invalid {
                step: Some(index),
                cause,
            })
        })
        .collect()
}

const ACTION: &str = "mbt::actionTaken";
const PICKS: &str = "mbt::nondetPicks";
type Fields = BTreeMap<String, NodeId>;

/// Preserve the original JSON bytes except for the states after the mismatch.
#[cfg(feature = "python")]
pub fn trace_prefix(bytes: &[u8], last_step: usize) -> Option<Vec<u8>> {
    let (doc, history) = states_document(bytes)?;
    let last = *doc.array(history)?.get(last_step)?;
    let closing_bracket = doc.ranges[history].end - 1;
    let cutoff = doc.ranges[last].end;
    Some([&bytes[..cutoff], &bytes[closing_bracket..]].concat())
}

#[cfg(feature = "python")]
fn states_document(bytes: &[u8]) -> Option<(Document, NodeId)> {
    let doc = Document::with_offsets(std::str::from_utf8(bytes).ok()?).ok()?;
    let states = *doc.object(doc.root)?.get("states")?;
    Some((doc, states))
}

#[cfg(feature = "python")]
fn initial_state(bytes: &[u8]) -> Option<Value> {
    let doc = Document::parse(std::str::from_utf8(bytes).ok()?).ok()?;
    let states = *doc.object(doc.root)?.get("states")?;
    let id = *doc.array(states)?.first()?;
    expected_value(&doc, id, doc.object(id)?, &[])
}

#[cfg(feature = "python")]
pub fn prepare_candidate(
    source: &[u8],
    candidate: &[u8],
    retained: &[usize],
    selection: &Selection,
) -> Option<Vec<u8>> {
    let candidate = restore_mbt(source, candidate, retained)?;
    let same_initial = initial_state(source)
        .zip(initial_state(&candidate))
        .is_some_and(|(source, candidate)| source == candidate);
    if !same_initial {
        return None;
    }
    let original = decode_trace(source, selection).ok()?;
    let evaluated = decode_trace(&candidate, selection).ok()?;
    evaluated
        .iter()
        .zip(retained)
        .all(|(step, &index)| {
            original
                .get(index)
                .is_some_and(|original| step.action == original.action)
        })
        .then_some(candidate)
}

#[cfg(feature = "python")]
pub fn recorded_picks(bytes: &[u8]) -> Option<Vec<Value>> {
    let (doc, states) = states_document(bytes)?;
    doc.array(states)?
        .iter()
        .map(|&id| {
            let state = doc.object(id)?;
            let picks = state.get(PICKS).map(|&id| record(&doc, id));
            let picks = match picks {
                Some(fields) => Some(fields?),
                None => None,
            };
            decode_arguments(&doc, picks).map(Value::Record)
        })
        .collect()
}

/// Named tests emit model states without simulation metadata. Carry only the
/// prescribed operation and its picks over to the newly evaluated states.
#[cfg(feature = "python")]
fn restore_mbt(source: &[u8], candidate: &[u8], retained: &[usize]) -> Option<Vec<u8>> {
    let (source_doc, source_states) = states_document(source)?;
    let (candidate_doc, candidate_states) = states_document(candidate)?;
    let source_states = source_doc.array(source_states)?;
    let candidate_states = candidate_doc.array(candidate_states)?;
    if candidate_states.len() != retained.len() {
        return None;
    }
    let mut insertions = Vec::new();
    let mut declarations = std::collections::BTreeSet::new();
    for (&state, &original) in candidate_states.iter().zip(retained) {
        let fields = candidate_doc.object(state)?;
        let original = source_doc.object(*source_states.get(original)?)?;
        let mut additions = Vec::new();
        for key in [ACTION, PICKS] {
            if let Some(&value) = original.get(key) {
                if !fields.is_empty() || !additions.is_empty() {
                    additions.push(b',');
                }
                additions.extend_from_slice(format!("\"{key}\":").as_bytes());
                additions.extend_from_slice(&source[source_doc.ranges[value].clone()]);
                declarations.insert(key);
            }
        }
        if !additions.is_empty() {
            insertions.push((candidate_doc.ranges[state].end - 1, additions));
        }
    }
    let vars_id = *candidate_doc.object(candidate_doc.root)?.get("vars")?;
    let vars = candidate_doc.array(vars_id)?;
    let mut new_vars = Vec::new();
    for key in declarations {
        if !vars.iter().any(|&id| candidate_doc.text(id) == Some(key)) {
            if !vars.is_empty() || !new_vars.is_empty() {
                new_vars.push(b',');
            }
            new_vars.extend_from_slice(format!("\"{key}\"").as_bytes());
        }
    }
    insertions.push((candidate_doc.ranges[vars_id].end - 1, new_vars));
    insertions.sort_unstable_by_key(|(offset, _)| *offset);
    let mut output = Vec::with_capacity(candidate.len());
    let mut start = 0;
    for (offset, bytes) in insertions {
        output.extend_from_slice(&candidate[start..offset]);
        output.extend_from_slice(&bytes);
        start = offset;
    }
    output.extend_from_slice(&candidate[start..]);
    Some(output)
}

fn decode_step(
    doc: &Document,
    id: NodeId,
    vars: &[&str],
    selection: &Selection,
) -> Result<TraceStep, &'static str> {
    let fields = doc.object(id).ok_or("ITF state must be a record")?;
    if !vars.iter().all(|&var| fields.contains_key(var)) {
        return Err("ITF state omits a declared variable");
    }
    let (name, members) =
        operation(doc, id, fields, &selection.action_path).ok_or("invalid operation")?;
    let arguments = decode_arguments(doc, members).ok_or("invalid operation argument")?;
    let expected = selection
        .state_path
        .as_deref()
        .map(|path| expected_value(doc, id, fields, path).ok_or("invalid expected value"))
        .transpose()?;
    Ok(TraceStep {
        action: Action {
            name: name.to_owned(),
            arguments,
        },
        expected,
    })
}

fn decode_arguments(doc: &Document, members: Option<&Fields>) -> Option<BTreeMap<String, Value>> {
    let mut arguments = BTreeMap::new();
    for (key, &id) in members.into_iter().flatten() {
        let inner = match tagged(doc, id) {
            Some(("None", payload)) if empty_tuple(doc, payload) => continue,
            Some(("Some", payload)) => payload,
            _ => id,
        };
        arguments.insert(key.clone(), decode_value(doc, inner)?);
    }
    Some(arguments)
}

fn expected_value(doc: &Document, id: NodeId, fields: &Fields, path: &[String]) -> Option<Value> {
    if path.is_empty() {
        fields
            .iter()
            .filter(|(name, _)| !matches!(name.as_str(), "#meta" | ACTION | PICKS))
            .map(|(key, &id)| Some((key.clone(), decode_value(doc, id)?)))
            .collect::<Option<_>>()
            .map(Value::Record)
    } else {
        pick_path(doc, id, path).and_then(|id| decode_value(doc, id))
    }
}

fn operation<'a>(
    doc: &'a Document,
    id: NodeId,
    fields: &'a Fields,
    path: &[String],
) -> Option<(&'a str, Option<&'a Fields>)> {
    if path.is_empty() {
        return Some((
            doc.text(*fields.get(ACTION)?)?,
            Some(record(doc, *fields.get(PICKS)?)?),
        ));
    }
    let (name, payload) = tagged(doc, pick_path(doc, id, path)?)?;
    if name.is_empty() {
        return None;
    }
    if empty_tuple(doc, payload) {
        return Some((name, None));
    }
    Some((name, Some(record(doc, payload)?)))
}

fn tagged(doc: &Document, id: NodeId) -> Option<(&str, NodeId)> {
    let fields = doc.object(id)?;
    if fields.len() != 2 {
        return None;
    }
    Some((doc.text(*fields.get("tag")?)?, *fields.get("value")?))
}

fn empty_tuple(doc: &Document, id: NodeId) -> bool {
    doc.object(id)
        .filter(|fields| fields.len() == 1)
        .and_then(|fields| fields.get("#tup"))
        .and_then(|&id| doc.array(id))
        .is_some_and(<[_]>::is_empty)
}

fn reserved(key: &str) -> bool {
    matches!(
        key,
        "#bigint" | "#tup" | "#set" | "#map" | "#unserializable"
    )
}

fn record(doc: &Document, id: NodeId) -> Option<&Fields> {
    doc.object(id)
        .filter(|fields| !fields.keys().any(|k| reserved(k)))
}

fn pick_path(doc: &Document, start: NodeId, path: &[String]) -> Option<NodeId> {
    path.iter()
        .try_fold(start, |id, key| record(doc, id)?.get(key).copied())
}

/// A fixture or trace value uses exactly the same decoding and normalization rules.
fn decode_value(doc: &Document, id: NodeId) -> Option<Value> {
    with_stack(|| decode_node(doc, id))
}

fn decode_node(doc: &Document, id: NodeId) -> Option<Value> {
    match &doc.nodes[id] {
        Node::Bool(value) => Some(Value::Bool(*value)),
        Node::Text(text) => Some(Value::Text(text.clone())),
        Node::Array(items) => items
            .iter()
            .map(|&i| decode_value(doc, i))
            .collect::<Option<_>>()
            .map(Value::List),
        Node::Object(fields) => {
            if let Some((tag, &payload)) = fields.iter().next().filter(|_| fields.len() == 1) {
                match tag.as_str() {
                    "#bigint" => {
                        let value = doc.text(payload)?;
                        let digits = value.strip_prefix('-').unwrap_or(value);
                        if digits.is_empty() || !digits.bytes().all(|digit| digit.is_ascii_digit())
                        {
                            return None;
                        }
                        return value.parse().ok().map(Value::Integer);
                    }
                    "#tup" => {
                        return doc
                            .array(payload)?
                            .iter()
                            .map(|&i| decode_value(doc, i))
                            .collect::<Option<_>>()
                            .map(Value::Tuple);
                    }
                    "#set" => {
                        return doc
                            .array(payload)?
                            .iter()
                            .map(|&i| decode_value(doc, i))
                            .collect::<Option<_>>()
                            .map(Value::Set);
                    }
                    "#map" => {
                        let mut map = BTreeMap::new();
                        for &pair in doc.array(payload)? {
                            let &[key, value] = doc.array(pair)? else {
                                return None;
                            };
                            if map
                                .insert(decode_value(doc, key)?, decode_value(doc, value)?)
                                .is_some()
                            {
                                return None;
                            }
                        }
                        return Some(Value::Map(map));
                    }
                    _ => {}
                }
            }
            record(doc, id)?
                .iter()
                .map(|(k, &v)| Some((k.clone(), decode_value(doc, v)?)))
                .collect::<Option<_>>()
                .map(Value::Record)
        }
        Node::Number | Node::Null => None,
    }
}

#[cfg(test)]
pub fn fixture_value(text: &str) -> Option<Value> {
    let doc = Document::parse(text).ok()?;
    decode_value(&doc, doc.root)
}

#[cfg(test)]
mod tests {
    use super::*;
    use rstest::rstest;

    #[rstest]
    #[case::invalid_utf8(b"\xff", "invalid UTF-8")]
    #[case::bom(b"\xef\xbb\xbf{}", "invalid JSON")]
    #[case::isolated_surrogate(br#"{"vars":[],"states":[],"unused":"\uD800"}"#, "invalid JSON")]
    #[case::decoded_duplicate(br#"{"vars":[],"states":[],"v":0,"\u0076":1}"#, "invalid JSON tree")]
    fn rejects_invalid_trace(#[case] bytes: &[u8], #[case] cause: &'static str) {
        let selection = Selection::default();

        let error = decode_trace(bytes, &selection).unwrap_err();

        assert_eq!(error, ItfError::Invalid { step: None, cause });
    }

    #[test]
    fn accepts_large_exponent_in_unselected_metadata() {
        let bytes = br##"{"vars":["n"],"states":[{"n":{"#bigint":"-00"},"mbt::actionTaken":"","mbt::nondetPicks":{}}],"unused":1e900000000000000000000000}"##;
        let selection = Selection {
            state_path: Some(vec!["n".into()]),
            ..Selection::default()
        };

        let trace = decode_trace(bytes, &selection).unwrap();

        assert_eq!(
            trace,
            vec![TraceStep {
                action: Action {
                    name: String::new(),
                    arguments: BTreeMap::new()
                },
                expected: Some(Value::Integer(0.into())),
            }]
        );
    }

    #[test]
    fn accepts_deep_unselected_metadata() {
        let metadata = format!("{}0{}", "[".repeat(150), "]".repeat(150));
        let bytes = format!(r#"{{"vars":[],"states":[],"unused":{metadata}}}"#);

        let error = decode_trace(bytes.as_bytes(), &Selection::default()).unwrap_err();

        assert_eq!(error, ItfError::Empty);
    }
}
