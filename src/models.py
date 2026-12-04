from livekit.agents import inference, llm
from livekit.agents.inference.llm import ReasoningEffort


def tool_calling_llm(model: str, reasoning: ReasoningEffort) -> llm.LLM:
    if reasoning == "none" or not model.startswith("openai/"):
        return inference.LLM(model=model, reasoning=reasoning)
    # External: OpenAI's Chat Completions API does not reason on a turn that carries function tools; its Responses API does.
    return inference.responses.LLM(
        model, reasoning=reasoning, extra_kwargs={"store": False}
    )
