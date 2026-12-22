import { motion } from "framer-motion";
import {
  GripVertical,
  Pencil,
  Clock,
  Radio,
  Send,
  Rocket,
} from "lucide-react";

export default function QueueCard({
  article,
  position,
  onSendBack,
  onEdit,
  onPublish,
}) {
  const text = article?.content || "";

  const preview = text
    ? text.trim().split(/\s+/).slice(0, 80).join(" ") +
      (text.trim().split(/\s+/).length > 80 ? "..." : "")
    : "No article text available.";

  const formatDate = (date) => {
    if (!date) return "Unknown time";

    try {
      return new Date(date).toLocaleString([], {
        month: "short",
        day: "numeric",
        hour: "2-digit",
        minute: "2-digit",
      });
    } catch {
      return "Unknown time";
    }
  };

  const score =
    article?.editorScore !== undefined && article?.editorScore !== null
      ? article.editorScore
      : null;
  const confidence =
    article?.editorConfidence !== undefined &&
    article?.editorConfidence !== null
      ? article.editorConfidence
      : null;
  const wasEdited = Boolean(
    article?.originalContent &&
      article?.content &&
      article.originalContent !== article.content,
  );

  return (
    <motion.article
      layout
      whileHover={{ y: -1 }}
      className="group rounded-lg border border-zinc-800 bg-zinc-900 p-3 transition-colors hover:border-zinc-700"
    >
      <div className="flex gap-3">
        {/* Queue Position */}

        <div className="flex shrink-0 flex-col items-center pt-1">
          <GripVertical size={15} className="mb-1 text-zinc-700" />

          <span className="flex h-6 w-6 items-center justify-center rounded-md bg-zinc-800 text-[11px] font-semibold text-zinc-400">
            {position}
          </span>
        </div>

        {/* Article Content */}

        <div className="min-w-0 flex-1">
          {/* Metadata */}

          <div className="mb-1.5 flex items-center gap-3 text-[11px] text-zinc-500">
            <span className="flex min-w-0 items-center gap-1.5">
              <Radio size={12} />
              <span className="truncate">
                {article?.source || "Unknown source"}
              </span>
            </span>

            <span className="flex shrink-0 items-center gap-1.5">
              <Clock size={12} />
              {formatDate(article?.postedAt)}
            </span>
          </div>

          {/* AI decision metadata */}

          <div className="mb-2 flex min-h-[1.25rem] flex-wrap items-center gap-1.5 text-[10px]">
            <span
              className="rounded bg-emerald-950 px-1.5 py-0.5 font-medium text-emerald-400"
              title={(article?.editorReasons || []).join(", ")}
            >
              AI ready
            </span>

            {score !== null && (
              <span className="rounded bg-zinc-800 px-1.5 py-0.5 text-zinc-400">
                score {score}
              </span>
            )}

            {confidence !== null && (
              <span className="rounded bg-zinc-800 px-1.5 py-0.5 text-zinc-500">
                {Math.round(Number(confidence) * 100)}% conf
              </span>
            )}

            {article?.editorContentType &&
              article.editorContentType !== "other" && (
                <span className="rounded bg-zinc-800 px-1.5 py-0.5 text-zinc-500">
                  {article.editorContentType}
                </span>
              )}

            {wasEdited && (
              <span className="rounded bg-blue-950 px-1.5 py-0.5 text-blue-300">
                AI edited
              </span>
            )}
          </div>

          {/* Title */}

          {article?.title && (
            <h3 className="mb-1.5 line-clamp-2 text-sm font-medium text-zinc-200">
              {article.title}
            </h3>
          )}

          {/* Preview */}

          <p className="line-clamp-3 text-xs leading-5 text-zinc-500">
            {preview}
          </p>

          {/* Editor summary */}

          {article?.editorSummary && (
            <p className="mt-1.5 line-clamp-2 text-[11px] italic leading-5 text-zinc-600">
              {article.editorSummary}
            </p>
          )}

          {/* Actions */}

          <div className="mt-3 flex flex-wrap items-center justify-end gap-1.5 border-t border-zinc-800 pt-3">
            <button
              onClick={onEdit}
              className="flex items-center gap-1.5 rounded-md px-2.5 py-1.5 text-xs text-zinc-500 transition hover:bg-zinc-800 hover:text-zinc-200 active:scale-[0.97]"
            >
              <Pencil size={13} />
              Edit
            </button>

            <button
              onClick={onSendBack}
              className="flex items-center gap-1.5 rounded-md px-2.5 py-1.5 text-xs text-zinc-500 transition hover:bg-amber-950/40 hover:text-amber-400 active:scale-[0.97]"
            >
              <Send size={13} />
              Send back
            </button>

            <button
              onClick={onPublish}
              className="flex items-center gap-1.5 rounded-md bg-white px-2.5 py-1.5 text-xs font-medium text-black transition hover:bg-zinc-200 active:scale-[0.97]"
            >
              <Rocket size={13} />
              Publish
            </button>
          </div>
        </div>
      </div>
    </motion.article>
  );
}
