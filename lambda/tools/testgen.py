from typing import Dict

from shared.review import generate_unit_test_prompt, invoke_text_model


def generate_unit_test(code: str) -> Dict:
    prompt = generate_unit_test_prompt(code)
    return {"test_code": invoke_text_model(prompt, temperature=0.2, max_tokens=2000)}
