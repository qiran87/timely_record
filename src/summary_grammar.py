"""GBNF generator for the fixed provisional minutes shape."""


def grammar(languages: list[str], allowed_ids: list[str] | None = None) -> str:
    if languages not in (["zh"], ["en"], ["zh", "en"]):
        raise ValueError(languages)
    text_fields = ' "," ws '.join(f'"\\\"{lang}\\\"" ws ":" ws string' for lang in languages)
    if allowed_ids is not None and (not allowed_ids or any(not s.startswith("seg_") for s in allowed_ids)):
        raise ValueError("Invalid allowed segment IDs")
    id_rule = ('id ::= (' + ' | '.join(f'"\\\"{sid}\\\""' for sid in sorted(set(allowed_ids))) + ') ws\n') if allowed_ids else 'id ::= string\n'
    return (
        'root ::= "{" ws "\\\"abstract\\\"" ws ":" ws claim-array "," ws '
        '"\\\"topics\\\"" ws ":" ws claim-array "," ws '
        '"\\\"decisions\\\"" ws ":" ws claim-array "," ws '
        '"\\\"action_items\\\"" ws ":" ws action-array "," ws '
        '"\\\"risks\\\"" ws ":" ws claim-array "," ws '
        '"\\\"open_questions\\\"" ws ":" ws claim-array "}" ws\n'
        'claim-array ::= "[" ws (claim ("," ws claim)*)? "]" ws\n'
        'action-array ::= "[" ws (action ("," ws action)*)? "]" ws\n'
        'claim ::= "{" ws "\\\"texts\\\"" ws ":" ws texts "," ws "\\\"segment_ids\\\"" ws ":" ws ids "}" ws\n'
        'action ::= "{" ws "\\\"task_texts\\\"" ws ":" ws texts "," ws '
        '"\\\"owner_text\\\"" ws ":" ws nullable "," ws '
        '"\\\"due_date_text\\\"" ws ":" ws nullable "," ws '
        '"\\\"due_date_iso\\\"" ws ":" ws nullable "," ws '
        '"\\\"segment_ids\\\"" ws ":" ws ids "}" ws\n'
        'texts ::= "{" ws ' + text_fields + ' "}" ws\n'
        'ids ::= "[" ws id ("," ws id){0,3} "]" ws\n'
        + id_rule
        + 'nullable ::= string | "null" ws\n'
        'string ::= "\\\"" ([^"\\\\\\x7F\\x00-\\x1F] | "\\\\" (["\\\\bfnrt] | "u" [0-9a-fA-F]{4}))* "\\\"" ws\n'
        'ws ::= | " " | "\\n" [ \\t]{0,20}\n'
    )
