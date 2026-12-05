"""GBNF generator for the fixed provisional minutes shape."""


def grammar(languages: list[str], allowed_ids: list[str] | None = None,
            max_items: int | None = None, text_chars: int | None = None) -> str:
    if languages not in (["zh"], ["en"], ["zh", "en"]):
        raise ValueError(languages)
    text_fields = ' "," ws '.join(f'"\\\"{lang}\\\"" ws ":" ws string' for lang in languages)
    if allowed_ids is not None and (not allowed_ids or any(not s.startswith("seg_") for s in allowed_ids)):
        raise ValueError("Invalid allowed segment IDs")
    if max_items is not None and (not isinstance(max_items, int) or not 1 <= max_items <= 32):
        raise ValueError("Invalid item limit")
    if text_chars is not None and (not isinstance(text_chars, int) or not 20 <= text_chars <= 500):
        raise ValueError("Invalid text character limit")
    id_rule = ('id ::= (' + ' | '.join(f'"\\\"{sid}\\\""' for sid in sorted(set(allowed_ids))) + ') ws\n') if allowed_ids else 'id ::= string\n'
    string_rule = 'string ::= "\\\"" ([^"\\\\\\x7F\\x00-\\x1F] | "\\\\" (["\\\\bfnrt] | "u" [0-9a-fA-F]{4}))* "\\\"" ws\n'
    if text_chars is not None:
        head, tail = string_rule.rsplit('*', 1)
        string_rule = head + f'{{0,{text_chars}}}' + tail
    result = (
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
        + string_rule
        + 'ws ::= | " " | "\\n" [ \\t]{0,20}\n'
    )
    if max_items is not None:
        for kind in ('claim', 'action'):
            result = result.replace(
                f'{kind}-array ::= "[" ws ({kind} ("," ws {kind})*)? "]" ws\n',
                f'{kind}-array ::= "[" ws ({kind} ("," ws {kind}){{0,{max_items - 1}}})? "]" ws\n')
    return result
