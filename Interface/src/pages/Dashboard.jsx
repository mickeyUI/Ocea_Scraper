import { useCallback, useEffect, useMemo, useState } from "react";
import { motion, AnimatePresence } from "framer-motion";
import {
  Play,
  Trash2,
  RefreshCw,
  Inbox,
  ListTodo,
  CheckCircle2,
} from "lucide-react";
import { toast } from "sonner";

import UnprocessedCard from "../components/UnprocessedCard";
import QueueCard from "../components/QueueCard";
import ProcessedCard from "../components/ProcessedCard";
import OpenPanel from "../components/OpenPanel";
import ProcessedPanel from "../components/ProcessedPanel";
import { api } from "../services/api";

const REFRESH_MS = 30000;

const itemKey = (article) => {
  const source = article?.source || article?.channelSource || "";
  const id = article?.id ?? article?.postId ?? article?.sourceKey ?? "";
  return `${source}::${id}`;
};

const isQueueItem = (article) => article?.editorDecision === "publish";

export default function Dashboard() {
  const [unprocessed, setUnprocessed] = useState([]);
  const [processed, setProcessed] = useState([]);
  const [workerStatus, setWorkerStatus] = useState(null);

  const [scrapedFilter, setScrapedFilter] = useState("all");

  const [selectedArticle, setSelectedArticle] = useState(null);
  const [panelOpen, setPanelOpen] = useState(false);
  const [processedOpen, setProcessedOpen] = useState(false);
  const [processedViewLang, setProcessedViewLang] = useState("Amh");

  const [isScraping, setIsScraping] = useState(false);
  const [isProcessing, setIsProcessing] = useState(false);
  const [isClearing, setIsClearing] = useState(false);
  const [isRefreshing, setIsRefreshing] = useState(false);
  const [publishingKey, setPublishingKey] = useState(null);

  /*
   * --------------------------------------------------
   * DATA LOADING
   * --------------------------------------------------
   */

  const refreshDashboard = useCallback(async ({ silent = false } = {}) => {
    if (!silent) setIsRefreshing(true);

    try {
      const [fetchedUnprocessed, fetchedProcessed, fetchedStatus] =
        await Promise.allSettled([
          api.getUnprocessed(),
          api.getProcessed(),
          api.getAutoStatus(),
        ]);

      if (fetchedUnprocessed.status === "fulfilled") {
        setUnprocessed(
          Array.isArray(fetchedUnprocessed.value) ? fetchedUnprocessed.value : [],
        );
      }

      if (fetchedProcessed.status === "fulfilled") {
        setProcessed(
          Array.isArray(fetchedProcessed.value) ? fetchedProcessed.value : [],
        );
      }

      if (fetchedStatus.status === "fulfilled") {
        const status = fetchedStatus.value;
        setWorkerStatus(status && typeof status === "object" ? status : null);
      }
    } catch (error) {
      console.error("Failed to load dashboard:", error);
    } finally {
      if (!silent) setIsRefreshing(false);
    }
  }, []);

  useEffect(() => {
    refreshDashboard();
  }, [refreshDashboard]);

  // Pick up AI edits made by auto_worker.py while the dashboard is open.
  useEffect(() => {
    const tick = () => {
      if (document.visibilityState === "visible") {
        refreshDashboard({ silent: true });
      }
    };

    const intervalId = window.setInterval(tick, REFRESH_MS);
    return () => window.clearInterval(intervalId);
  }, [refreshDashboard]);

  /*
   * --------------------------------------------------
   * DERIVED COLUMNS
   * --------------------------------------------------
   */

  const queue = useMemo(() => {
    return unprocessed.filter(isQueueItem).sort((a, b) => {
      const scoreA = Number(a?.editorScore ?? -1);
      const scoreB = Number(b?.editorScore ?? -1);

      if (scoreB !== scoreA) return scoreB - scoreA;

      const dateA = new Date(a?.postedAt || 0).getTime();
      const dateB = new Date(b?.postedAt || 0).getTime();
      return dateB - dateA;
    });
  }, [unprocessed]);

  const scrapedAll = useMemo(
    () => unprocessed.filter((article) => !isQueueItem(article)),
    [unprocessed],
  );

  const scrapedCounts = useMemo(() => {
    const counts = { all: scrapedAll.length, new: 0, review: 0, drop: 0 };

    for (const article of scrapedAll) {
      if (article?.editorDecision === "review") counts.review += 1;
      else if (article?.editorDecision === "drop") counts.drop += 1;
      else counts.new += 1;
    }

    return counts;
  }, [scrapedAll]);

  const scraped = useMemo(() => {
    if (scrapedFilter === "all") return scrapedAll;

    if (scrapedFilter === "new") {
      return scrapedAll.filter(
        (article) =>
          article?.editorDecision !== "review" &&
          article?.editorDecision !== "drop",
      );
    }

    return scrapedAll.filter(
      (article) => article?.editorDecision === scrapedFilter,
    );
  }, [scrapedAll, scrapedFilter]);

  /*
   * --------------------------------------------------
   * SCRAPER ACTIONS
   * --------------------------------------------------
   */

  const handleStartScraping = async () => {
    if (isScraping) return;

    try {
      setIsScraping(true);
      await api.startScrapping();
      await refreshDashboard({ silent: true });
      toast.success(
        "Scraping finished. The AI worker will analyze new posts on its next cycle.",
      );
    } catch (error) {
      console.error("Scraping failed:", error);
      toast.error(error?.message || "Scraping failed");
    } finally {
      setIsScraping(false);
    }
  };

  const handleClearList = async () => {
    if (isClearing) return;

    const confirmed = window.confirm(
      "Are you sure you want to clear all scraped articles? This also clears the AI queue.",
    );

    if (!confirmed) return;

    try {
      setIsClearing(true);
      await api.clearUnprocessed();
      await refreshDashboard({ silent: true });
      toast.success("Scraped list cleared");
    } catch (error) {
      console.error("Failed to clear list:", error);
      toast.error(error?.message || "Failed to clear list");
    } finally {
      setIsClearing(false);
    }
  };

  /*
   * --------------------------------------------------
   * ARTICLE ACTIONS
   * --------------------------------------------------
   */

  const handleEdit = async (article) => {
    try {
      await api.editUnprocessed(article);
      await refreshDashboard({ silent: true });
      handleClosePanel();
      toast.success("Article updated");
    } catch (error) {
      console.error("Couldn't edit article:", error);
      toast.error(error?.message || "Couldn't save article");
    }
  };

  const handleSaveProcessedCategory = async ({ id, category }) => {
    const res = await api.updateProcessedCategory(id, category);
    const nextCategory = res?.category || category;

    setProcessed((current) =>
      current.map((item) =>
        String(item.id) === String(id)
          ? { ...item, category: nextCategory }
          : item,
      ),
    );

    setSelectedArticle((current) =>
      current && String(current.id) === String(id)
        ? { ...current, category: nextCategory }
        : current,
    );
  };

  const handleOpenProcessed = (article) => {
    setSelectedArticle(article);
    setProcessedOpen(true);
  };

  const handleClosePanel = () => {
    setPanelOpen(false);
    setProcessedOpen(false);
    // Give the closing animation time to finish
    setTimeout(() => {
      setSelectedArticle(null);
    }, 200);
  };

  /*
   * --------------------------------------------------
   * PUBLISHING
   * --------------------------------------------------
   */

  const handleProcessArticle = async (article) => {
    const key = itemKey(article);
    if (publishingKey) return;

    const confirmed = window.confirm(
      "Publish this article now? It will be translated, summarized and sent to Firebase.",
    );

    if (!confirmed) return;

    try {
      setPublishingKey(key);
      const result = await api.process([article]);
      const failed = result?.failed || [];

      if (failed.length > 0) {
        toast.error("Publishing failed. The article stays in the list.");
      } else {
        toast.success("Article published");
      }

      await refreshDashboard({ silent: true });
    } catch (error) {
      console.error("Processing failed:", error);
      toast.error(error?.message || "Publishing failed");
    } finally {
      setPublishingKey(null);
    }
  };

  const handleProcessAll = async () => {
    if (isProcessing || queue.length === 0) return;

    const confirmed = window.confirm(
      `Publish ${queue.length} queued article${queue.length === 1 ? "" : "s"}?`,
    );

    if (!confirmed) return;

    try {
      setIsProcessing(true);
      const result = await api.process(queue);
      const publishedCount = (result?.processedItems || []).length;
      const failedCount = (result?.failed || []).length;

      if (failedCount > 0) {
        toast.warning(
          `${publishedCount} published, ${failedCount} failed and kept in the queue.`,
        );
      } else {
        toast.success(
          `${publishedCount} article${publishedCount === 1 ? "" : "s"} published`,
        );
      }

      await refreshDashboard({ silent: true });
    } catch (error) {
      console.error("Processing failed:", error);
      toast.error(error?.message || "Publishing failed");
    } finally {
      setIsProcessing(false);
    }
  };

  const handleSendBack = async (article) => {
    try {
      await api.setQueueDecision({
        id: article.id,
        source: article.source,
        decision: "review",
      });
      toast.success("Sent back to review");
      await refreshDashboard({ silent: true });
    } catch (error) {
      console.error("Couldn't update queue:", error);
      toast.error(error?.message || "Couldn't update queue");
    }
  };

  /*
   * --------------------------------------------------
   * UI
   * --------------------------------------------------
   */

  return (
    <div className="min-h-screen bg-zinc-950 text-zinc-100">
      <div className="mx-auto w-full px-10">
        {/* ================= HEADER ================= */}

        <motion.header
          initial={{ opacity: 0, y: -10 }}
          animate={{ opacity: 1, y: 0 }}
          className="mb-6 flex flex-wrap items-center justify-between gap-4"
        >
          <div>
            <h1 className="text-2xl font-semibold tracking-tight">
              Telegram Scraper
            </h1>

            <p className="mt-1 text-sm text-zinc-500">
              Scrape, let the AI edit, review and publish your articles.
            </p>
          </div>

          <div className="flex flex-wrap items-center gap-3">
            <WorkerStatusPill status={workerStatus} />

            {/* REFRESH */}

            <button
              onClick={() => refreshDashboard()}
              disabled={isRefreshing}
              className="flex items-center gap-2 rounded-lg border border-zinc-800 bg-zinc-900 px-4 py-2.5 text-sm font-medium text-zinc-300 transition hover:border-zinc-700 hover:text-white disabled:cursor-not-allowed disabled:opacity-40"
            >
              <RefreshCw
                size={16}
                className={isRefreshing ? "animate-spin" : ""}
              />
              Refresh
            </button>

            {/* START SCRAPING */}

            <button
              onClick={handleStartScraping}
              disabled={isScraping}
              className="flex items-center gap-2 rounded-lg bg-white px-4 py-2.5 text-sm font-medium text-black transition hover:bg-zinc-200 disabled:cursor-not-allowed disabled:opacity-50"
            >
              {isScraping ? (
                <>
                  <RefreshCw size={16} className="animate-spin" />
                  Scraping...
                </>
              ) : (
                <>
                  <Play size={16} />
                  Start Scraping
                </>
              )}
            </button>

            {/* CLEAR LIST */}

            <button
              onClick={handleClearList}
              disabled={isClearing || unprocessed.length === 0}
              className="flex items-center gap-2 rounded-lg border border-zinc-800 bg-zinc-900 px-4 py-2.5 text-sm font-medium text-zinc-300 transition hover:border-red-900 hover:bg-red-950/30 hover:text-red-400 disabled:cursor-not-allowed disabled:opacity-40"
            >
              {isClearing ? (
                <RefreshCw size={16} className="animate-spin" />
              ) : (
                <Trash2 size={16} />
              )}
              Clear List
            </button>
          </div>
        </motion.header>

        {/* ================= STATS ================= */}

        <div className="mb-6 grid grid-cols-1 gap-4 sm:grid-cols-3">
          <StatCard
            icon={<Inbox size={18} />}
            label="All Scraped"
            value={scrapedAll.length}
            hint={`${scrapedCounts.review} need review · ${scrapedCounts.drop} dropped`}
          />

          <StatCard
            icon={<ListTodo size={18} />}
            label="Queue"
            value={queue.length}
            hint="AI-approved and ready"
          />

          <StatCard
            icon={<CheckCircle2 size={18} />}
            label="Published"
            value={processed.length}
            hint="Live in Firebase"
          />
        </div>

        {/* ================= MAIN DASHBOARD ================= */}

        <div className="grid grid-cols-1 gap-5 xl:grid-cols-3">
          {/* ================= ALL SCRAPED ================= */}

          <DashboardSection
            title="All Scraped"
            count={scrapedAll.length}
            description="Scraped posts not in the AI queue."
            toolbar={
              <FilterChips
                value={scrapedFilter}
                onChange={setScrapedFilter}
                counts={scrapedCounts}
              />
            }
          >
            <div className="space-y-3">
              <AnimatePresence mode="popLayout">
                {scraped.map((article) => (
                  <motion.div
                    key={itemKey(article)}
                    layout
                    initial={{ opacity: 0, scale: 0.97 }}
                    animate={{ opacity: 1, scale: 1 }}
                    exit={{ opacity: 0, scale: 0.97, x: -20 }}
                    transition={{ duration: 0.2 }}
                  >
                    <UnprocessedCard
                      article={article}
                      isPublishing={publishingKey === itemKey(article)}
                      onProcess={() => handleProcessArticle(article)}
                      onEdit={() => {
                        setSelectedArticle(article);
                        setPanelOpen(true);
                      }}
                    />
                  </motion.div>
                ))}
              </AnimatePresence>

              {scraped.length === 0 && (
                <EmptyState
                  icon={<Inbox size={22} />}
                  text={
                    scrapedAll.length === 0
                      ? "No scraped articles"
                      : "No articles match this filter"
                  }
                />
              )}
            </div>
          </DashboardSection>

          {/* ================= QUEUE ================= */}

          <DashboardSection
            title="Queue"
            count={queue.length}
            description="AI-approved and edited, ready to publish."
            action={
              <button
                onClick={handleProcessAll}
                disabled={queue.length === 0 || isProcessing}
                className="flex items-center gap-2 rounded-md bg-white px-3 py-1.5 text-xs font-medium text-black transition hover:bg-zinc-200 disabled:cursor-not-allowed disabled:opacity-40"
              >
                {isProcessing ? (
                  <RefreshCw size={13} className="animate-spin" />
                ) : (
                  <Play size={13} />
                )}
                {isProcessing ? "Publishing..." : "Publish All"}
              </button>
            }
          >
            <div className="space-y-3">
              <AnimatePresence mode="popLayout">
                {queue.map((article, index) => (
                  <motion.div
                    key={itemKey(article)}
                    layout
                    initial={{ opacity: 0, x: -20 }}
                    animate={{ opacity: 1, x: 0 }}
                    exit={{ opacity: 0, x: 20 }}
                  >
                    <QueueCard
                      article={article}
                      position={index + 1}
                      onSendBack={() => handleSendBack(article)}
                      onEdit={() => {
                        setSelectedArticle(article);
                        setPanelOpen(true);
                      }}
                      onPublish={() => handleProcessArticle(article)}
                    />
                  </motion.div>
                ))}
              </AnimatePresence>

              {queue.length === 0 && (
                <EmptyState
                  icon={<ListTodo size={22} />}
                  text="Queue is empty — no AI-approved posts yet"
                />
              )}
            </div>
          </DashboardSection>

          {/* ================= PUBLISHED ================= */}

          <DashboardSection
            title="Published"
            count={processed.length}
            description="Articles retrieved from Firebase."
            action={
              <div className="flex items-center gap-1 rounded-md border border-zinc-800 bg-zinc-900 p-1">
                <button
                  onClick={() => setProcessedViewLang("Amh")}
                  className={`rounded px-2.5 py-1 text-[11px] font-medium transition ${
                    processedViewLang === "Amh"
                      ? "bg-white text-black"
                      : "text-zinc-400 hover:text-zinc-200"
                  }`}
                >
                  Amharic
                </button>
                <button
                  onClick={() => setProcessedViewLang("En")}
                  className={`rounded px-2.5 py-1 text-[11px] font-medium transition ${
                    processedViewLang === "En"
                      ? "bg-white text-black"
                      : "text-zinc-400 hover:text-zinc-200"
                  }`}
                >
                  English
                </button>
              </div>
            }
          >
            <div className="space-y-3">
              <AnimatePresence mode="popLayout">
                {processed.map((article) => (
                  <motion.div
                    key={itemKey(article)}
                    layout
                    initial={{ opacity: 0, y: 10 }}
                    animate={{ opacity: 1, y: 0 }}
                    exit={{ opacity: 0, scale: 0.97 }}
                  >
                    <ProcessedCard
                      article={article}
                      viewLanguage={processedViewLang}
                      onOpen={() => handleOpenProcessed(article)}
                    />
                  </motion.div>
                ))}
              </AnimatePresence>

              {processed.length === 0 && (
                <EmptyState
                  icon={<CheckCircle2 size={22} />}
                  text="No published articles"
                />
              )}
            </div>
          </DashboardSection>
        </div>
      </div>

      {/* ================= OPEN PANEL ================= */}

      <AnimatePresence>
        {panelOpen && selectedArticle && (
          <OpenPanel
            article={selectedArticle}
            onClose={handleClosePanel}
            onSave={handleEdit}
          />
        )}
      </AnimatePresence>
      <AnimatePresence>
        {processedOpen && selectedArticle && (
          <ProcessedPanel
            article={selectedArticle}
            onClose={handleClosePanel}
            onSave={handleSaveProcessedCategory}
            viewLanguage={processedViewLang}
          />
        )}
      </AnimatePresence>
    </div>
  );
}

/*
 * =====================================================
 * SMALL INTERNAL COMPONENTS
 * =====================================================
 */

function DashboardSection({
  title,
  count,
  description,
  action,
  toolbar,
  children,
}) {
  return (
    <section className="min-w-0 rounded-xl border border-zinc-800 bg-zinc-900/40">
      {/* Section Header */}

      <div className="flex items-start justify-between border-b border-zinc-800 px-4 py-4">
        <div>
          <div className="flex items-center gap-2">
            <h2 className="text-sm font-semibold text-zinc-100">{title}</h2>

            <span className="rounded-full bg-zinc-800 px-2 py-0.5 text-xs text-zinc-400">
              {count}
            </span>
          </div>

          <p className="mt-1 text-xs text-zinc-500">{description}</p>
        </div>

        {action && <div>{action}</div>}
      </div>

      {/* Toolbar */}

      {toolbar && (
        <div className="border-b border-zinc-800 px-3 py-2">{toolbar}</div>
      )}

      {/* Cards */}

      <div className="max-h-[calc(100vh-250px)] overflow-y-auto p-3">
        {children}
      </div>
    </section>
  );
}

function StatCard({ icon, label, value, hint }) {
  return (
    <motion.div
      whileHover={{ y: -2 }}
      className="rounded-xl border border-zinc-800 bg-zinc-900/40 p-4"
    >
      <div className="flex items-center gap-3">
        <div className="flex h-9 w-9 items-center justify-center rounded-lg bg-zinc-800 text-zinc-400">
          {icon}
        </div>

        <div>
          <p className="text-xs text-zinc-500">{label}</p>

          <p className="mt-0.5 text-lg font-semibold">{value}</p>

          {hint && <p className="mt-0.5 text-[10px] text-zinc-600">{hint}</p>}
        </div>
      </div>
    </motion.div>
  );
}

function FilterChips({ value, onChange, counts }) {
  const filters = [
    { id: "all", label: "All", count: counts.all },
    { id: "new", label: "New", count: counts.new },
    { id: "review", label: "Review", count: counts.review },
    { id: "drop", label: "Dropped", count: counts.drop },
  ];

  return (
    <div className="flex flex-wrap items-center gap-1.5">
      {filters.map((filter) => {
        const active = value === filter.id;

        return (
          <button
            key={filter.id}
            onClick={() => onChange(filter.id)}
            className={`rounded-md px-2 py-1 text-[11px] font-medium transition ${
              active
                ? "bg-white text-black"
                : "text-zinc-400 hover:bg-zinc-800 hover:text-zinc-200"
            }`}
          >
            {filter.label}{" "}
            <span className={active ? "text-black/60" : "text-zinc-600"}>
              {filter.count}
            </span>
          </button>
        );
      })}
    </div>
  );
}

function WorkerStatusPill({ status }) {
  const running = Boolean(status?.running);
  const mode = status?.mode;
  const lastFinished = status?.lastCycle?.finishedAt;
  const updatedAt = status?.updatedAt;

  const title = [
    mode ? `mode: ${mode}` : null,
    lastFinished ? `last cycle: ${formatDateTime(lastFinished)}` : null,
    updatedAt ? `status updated: ${formatDateTime(updatedAt)}` : null,
  ]
    .filter(Boolean)
    .join("\n");

  return (
    <div
      title={title || "Auto worker status unavailable"}
      className="flex items-center gap-2 rounded-lg border border-zinc-800 bg-zinc-900 px-3 py-2.5 text-xs text-zinc-400"
    >
      <span
        className={`h-2 w-2 rounded-full ${
          running ? "bg-emerald-400" : "bg-zinc-600"
        }`}
      />

      <span>
        Worker {running ? "running" : "idle"}
        {mode ? ` · ${mode}` : ""}
      </span>
    </div>
  );
}

function formatDateTime(value) {
  if (!value) return "unknown";

  try {
    return new Date(value).toLocaleString([], {
      month: "short",
      day: "numeric",
      hour: "2-digit",
      minute: "2-digit",
    });
  } catch {
    return "unknown";
  }
}

function EmptyState({ icon, text }) {
  return (
    <div className="flex min-h-[180px] flex-col items-center justify-center rounded-lg border border-dashed border-zinc-800 text-zinc-600">
      {icon}

      <p className="mt-2 max-w-[220px] text-center text-xs">{text}</p>
    </div>
  );
}
