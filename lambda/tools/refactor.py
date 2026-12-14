from typing import Dict

from shared.review import generate_refactor_prompt, invoke_text_model


def suggest_refactor(code: str, focus: str = "maintainability") -> Dict:
    prompt = generate_refactor_prompt(code, focus)
    return {"suggestion": invoke_text_model(prompt, temperature=0.3, max_tokens=3000)}
