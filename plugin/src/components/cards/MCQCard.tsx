import { MCQFlashcard } from "../../core/types";

interface MCQCardProps {
    card: MCQFlashcard;
    selectedAnswer: number | null;
    onAnswer: (index: number) => void;
    /** One per choice; shown under each option once answered. */
    rationales?: string[];
}

export function MCQCard({ card, selectedAnswer, onAnswer, rationales }: MCQCardProps) {
    const answered = selectedAnswer !== null;

    return (
        <div className="echovault-choices">
            {card.choices.map((choice, i) => {
                let cls = "echovault-btn echovault-btn-choice";
                if (answered) {
                    if (i === card.correctIndex) {
                        cls += " echovault-btn-choice-correct";
                    } else if (i === selectedAnswer) {
                        cls += " echovault-btn-choice-incorrect";
                    } else {
                        cls += " echovault-btn-choice-disabled";
                    }
                }

                return (
                    <button
                        key={i}
                        className={cls}
                        disabled={answered}
                        onClick={() => onAnswer(i)}
                    >
                        <span className="echovault-choice-label">{String.fromCharCode(65 + i)}.</span>
                        <span className="echovault-choice-text">
                            {choice}
                            {answered && rationales?.[i] && (
                                <span className="echovault-choice-rationale">{rationales[i]}</span>
                            )}
                        </span>
                    </button>
                );
            })}
        </div>
    );
}
