"""Bounded GBNF for the isolated A2 claim-evidence experiment."""


def grammar(unit_ids: list[str]) -> str:
    if not unit_ids or len(unit_ids) != len(set(unit_ids)) or any(
            len(value) != 64 or any(c not in "0123456789abcdef" for c in value)
            for value in unit_ids):
        raise ValueError("Expected unique SHA-256 unit IDs")
    ids = " | ".join(f'"\\\"{value}\\\""' for value in sorted(unit_ids))
    kinds = " | ".join(f'"\\\"{value}\\\""' for value in
                       ("assertion", "opinion", "example", "proposal", "decision",
                        "commitment", "risk", "question", "correction"))
    polarities = " | ".join(f'"\\\"{value}\\\""' for value in
                            ("positive", "negative", "mixed", "unknown"))
    modalities = " | ".join(f'"\\\"{value}\\\""' for value in
                            ("asserted", "possible", "conditional", "question", "unknown"))
    return (
        'root ::= "{" ws "\\\"items\\\"" ws ":" ws items "," ws '
        '"\\\"lexical_choices\\\"" ws ":" ws "[" ws "]" "}" ws\n'
        'items ::= "[" ws (item ("," ws item){0,5})? "]" ws\n'
        'item ::= "{" ws "\\\"id\\\"" ws ":" ws string "," ws '
        '"\\\"kind\\\"" ws ":" ws kind "," ws '
        '"\\\"text\\\"" ws ":" ws string "," ws '
        '"\\\"refs\\\"" ws ":" ws refs "," ws '
        '"\\\"polarity\\\"" ws ":" ws polarity "," ws '
        '"\\\"modality\\\"" ws ":" ws modality "," ws '
        '"\\\"condition\\\"" ws ":" ws nullable "," ws '
        '"\\\"owner\\\"" ws ":" ws nullable "," ws '
        '"\\\"due\\\"" ws ":" ws nullable "," ws '
        '"\\\"uncertain_slots\\\"" ws ":" ws strings "}" ws\n'
        'refs ::= "[" ws ref ("," ws ref){0,3} "]" ws\n'
        'ref ::= "{" ws "\\\"unit_id\\\"" ws ":" ws unit-id "," ws '
        '"\\\"char_start\\\"" ws ":" ws integer "," ws '
        '"\\\"char_end\\\"" ws ":" ws integer "," ws '
        '"\\\"quote\\\"" ws ":" ws string "," ws '
        '"\\\"source_hash\\\"" ws ":" ws string "}" ws\n'
        'strings ::= "[" ws (string ("," ws string){0,5})? "]" ws\n'
        f'unit-id ::= ({ids}) ws\n'
        f'kind ::= ({kinds}) ws\n'
        f'polarity ::= ({polarities}) ws\n'
        f'modality ::= ({modalities}) ws\n'
        'nullable ::= string | "null" ws\n'
        'integer ::= "0" ws | [1-9] [0-9]{0,6} ws\n'
        'string ::= "\\\"" ([^"\\\\\\x7F\\x00-\\x1F] | "\\\\" (["\\\\bfnrt] | "u" [0-9a-fA-F]{4}))* "\\\"" ws\n'
        'ws ::= | " " | "\\n" [ \\t]{0,20}\n'
    )
