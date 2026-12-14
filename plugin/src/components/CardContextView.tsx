import { App } from "obsidian";
import { CardContext } from "../core/card-context";
import { MarkdownText } from "./MarkdownText";

interface CardContextViewProps {
    app: App;
    context: CardContext;
    sourcePath?: string;
}

/** "Why" explanation + the note passage the card came from, shown under a revealed answer. */
export function CardContextView({ app, context, sourcePath }: CardContextViewProps) {
    const hasNote = !!sourcePath && sourcePath !== "manual";
    if (!context.explanation && !context.sourceExcerpt && !hasNote) return null;
    return (
        <div className="echovault-card-context">
            {context.explanation && (
                <div className="echovault-explanation">
                    <div className="echovault-context-label">Why</div>
                    <MarkdownText app={app} markdown={context.explanation} sourcePath={sourcePath} className="echovault-md" />
                </div>
            )}
            {(context.sourceExcerpt || hasNote) && (
                <div className="echovault-excerpt">
                    {context.sourceExcerpt && (
                        <MarkdownText app={app} markdown={context.sourceExcerpt} sourcePath={sourcePath}
                            className="echovault-md echovault-excerpt-quote" />
                    )}
                    {hasNote && (
                        <a className="echovault-excerpt-source" onClick={() => app.workspace.openLinkText(sourcePath!, "", false)}>
                            {sourcePath}
                        </a>
                    )}
                </div>
            )}
        </div>
    );
}
