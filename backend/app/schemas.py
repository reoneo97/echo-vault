from enum import Enum
from typing import Literal, Optional

from pydantic import BaseModel, Field, model_validator


class CardType(str, Enum):
    standard = "standard"
    true_false = "true_false"
    multiple_choice = "multiple_choice"


def _norm(s: str) -> str:
    return s.strip().strip("\"'").rstrip(".!?;:").strip().casefold()


class FlashcardPair(BaseModel):
    type: CardType = CardType.standard
    question: str
    answer: str
    options: Optional[list[str]] = None
    correct_answer: Optional[str] = None
    # Context shown after answering. Optional so older cards and partial outputs still parse.
    explanation: str = Field(
        default="",
        description="2-3 sentences explaining WHY the correct answer is correct (for true_false: why the "
        "statement is true or false), grounded in the note. Do not just restate the answer.",
    )
    option_rationales: Optional[list[str]] = Field(
        default=None,
        description="multiple_choice only: one short sentence per option, same order as options, saying "
        "why that option is correct or why it is wrong.",
    )
    source_excerpt: str = Field(
        default="",
        description="1-4 consecutive sentences copied VERBATIM from the note that support the answer.",
    )

    @model_validator(mode="after")
    def _snap_correct_answer(self) -> "FlashcardPair":
        # The plugin matches correct_answer to options by exact string, so a stray
        # period or case difference makes the card unanswerable. Snap near-misses;
        # a real mismatch raises so pydantic-ai asks the model to fix it.
        if self.type == CardType.multiple_choice:
            if not self.options or len(self.options) < 2:
                raise ValueError("multiple_choice card needs at least 2 options")
            if self.correct_answer not in self.options:
                matches = [o for o in self.options if _norm(o) == _norm(self.correct_answer or "")]
                if len(matches) != 1:
                    raise ValueError(
                        f"correct_answer {self.correct_answer!r} must be exactly one of options {self.options}"
                    )
                self.correct_answer = matches[0]
        elif self.type == CardType.true_false:
            value = _norm(self.correct_answer or "")
            if value not in ("true", "false"):
                raise ValueError(f"true_false correct_answer must be 'True' or 'False', got {self.correct_answer!r}")
            self.correct_answer = value.capitalize()
        # Rationales are only useful aligned 1:1 with options; drop rather than fail the card.
        if self.option_rationales is not None and (
            self.type != CardType.multiple_choice or len(self.option_rationales) != len(self.options or [])
        ):
            self.option_rationales = None
        return self


class ImageData(BaseModel):
    filename: str
    data: str  # base64-encoded
    media_type: str


class GenerateRequest(BaseModel):
    diff_content: str
    source_note: str = ""
    max_cards: int = 10
    images: list[ImageData] = []


class GenerateResponse(BaseModel):
    cards: list[FlashcardPair]


class FileDiffEntry(BaseModel):
    path: str
    diff_content: str
    full_content: str | None = None  # whole note; recorded as the manifest baseline when set
    images: list[ImageData] = []
    max_cards: int | None = None
    tags: list[str] = []
    vault_path: str = ""


class BatchGenerateRequest(BaseModel):
    files: list[FileDiffEntry]
    max_cards: int = 10
    source: Literal["live", "eval", "background", "mcp"] = "live"


class FileResultEntry(BaseModel):
    source_note: str
    cards: list[FlashcardPair]
    error: str | None = None


class BatchGenerateResponse(BaseModel):
    file_results: list[FileResultEntry]


class CardFeedbackEntry(BaseModel):
    card_id: str
    question: str
    answer: str
    source_note: str
    commit_hash: str
    decision: str  # "accepted" | "rejected" | "edited"
    original_type: str  # "qa" | "mcq" | "tf"
    edited_question: str | None = None
    edited_answer: str | None = None
    edited_type: str | None = None  # set only when type was changed


class ReviewEvent(BaseModel):
    card_id: str
    source_note: str
    card_type: str
    quality: int  # 0–5 (0 Again, 2 Hard, 4 Good, 5 Easy)
    reviewed_at: str
    interval_days: int
    repetition_number: int


class ReviewEventsRequest(BaseModel):
    events: list[ReviewEvent]


class FeedbackRequest(BaseModel):
    entries: list[CardFeedbackEntry]


class FeedbackResponse(BaseModel):
    status: str
    received: int


# ── Tutor ─────────────────────────────────────────────────────────────────────

class TutorMessage(BaseModel):
    role: str  # "user" | "assistant"
    content: str


class TutorChatRequest(BaseModel):
    session_id: str = Field(max_length=100)
    message: str = Field(min_length=1, max_length=8000)
    history: list[TutorMessage] = Field(default_factory=list, max_length=200)
    focus: str = Field("", max_length=500)  # e.g. "topic: courses/CS336" or "card: <id>"


class TutorChatResponse(BaseModel):
    session_id: str
    reply: str
    cards_referenced: list[str] = []
    assessment: str = "none"
    topic: str = ""
    cards: list[dict] = []  # {id, question, source} for cards_referenced that exist in the deck
