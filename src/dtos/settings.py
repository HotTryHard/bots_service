from pydantic import BaseModel, Field


class FasttextSettings(BaseModel):
    wordNGrams: int = Field(default=2, ge=1, le=6)
    epochs: int = Field(default=25, ge=1, le=200)
    lr: float = Field(default=0.5, gt=0.0, le=1.0)
    dim: int = Field(default=100, ge=10, le=1024)


class BertSettings(BaseModel):
    pass  # будет расширяться по мере реализации bert-тренера


MODEL_SETTINGS: dict[str, type] = {
    "fasttext": FasttextSettings,
    "bert": BertSettings,
}


def parse_settings(model_type: str, raw: dict | None) -> dict:
    cls = MODEL_SETTINGS.get(model_type)
    if cls is None:
        raise ValueError(f"Unknown model_type: {model_type}")
    return cls(**(raw or {})).model_dump()
