import { useEffect, useState } from "react";
import { motion, AnimatePresence } from "framer-motion";
import {
  Play,
  Trash2,
  RefreshCw,
  Inbox,
  ListTodo,
  CheckCircle2,
} from "lucide-react";

import UnprocessedCard from "../components/UnprocessedCard";
import QueueCard from "../components/QueueCard";
import ProcessedCard from "../components/ProcessedCard";
import OpenPanel from "../components/OpenPanel";
import ProcessedPanel from "../components/ProcessedPanel";
import { api } from "../services/api";

export default function Dashboard() {
  const [unprocessed, setUnprocessed] = useState([]);
  const [queue, setQueue] = useState([]);
  const [processed, setProcessed] = useState([]);

  const [selectedArticle, setSelectedArticle] = useState(null);
  const [panelOpen, setPanelOpen] = useState(false);
  const [processedOpen, setProcessedOpen] = useState(false);
  const [processedViewLang, setProcessedViewLang] = useState("Amh");

  const [isScraping, setIsScraping] = useState(false);
  const [isProcessing, setIsProcessing] = useState(false);
  const [isClearing, setIsClearing] = useState(false);

  /*
   * --------------------------------------------------
   * SCRAPER ACTIONS
   * --------------------------------------------------
   */
  useEffect(() => {
    const loadDashboard = async () => {
      try {
        const [fetchedUprocessed, fetchedProcessed] = await Promise.all([
          api.getUnprocessed(),
          api.getProcessed(),
        ]);
        setUnprocessed(Array.isArray(fetchedUprocessed) ? fetchedUprocessed : []);
        setProcessed(Array.isArray(fetchedProcessed) ? fetchedProcessed : []);
      } catch (error) {
        console.error("Failed to load dashboard:", error);
      }
    };
    loadDashboard();
  }, []);

  const handleStartScraping = async () => {
    if (isScraping) return;

    try {
      setIsScraping(true);
      console.log("Starting scraper...");
      await api.startScrapping();
      const fetchedUprocessed = await api.getUnprocessed();
      setUnprocessed(Array.isArray(fetchedUprocessed) ? fetchedUprocessed : []);
      // TODO:
      // Refresh unprocessed articles after scraping.
    } catch (error) {
      console.error("Scraping failed:", error);
    } finally {
      setIsScraping(false);
    }
  };

  const handleClearList = async () => {
    if (isClearing) return;

    const confirmed = window.confirm(
      "Are you sure you want to clear all unprocessed articles?",
    );

    if (!confirmed) return;

    try {
      setIsClearing(true);
      await api.clearUnprocessed();
      setUnprocessed([]);
    } catch (error) {
      console.error("Failed to clear list:", error);
    } finally {
      setIsClearing(false);
    }
  };

  /*
   * --------------------------------------------------
   * ARTICLE ACTIONS
   * --------------------------------------------------
   */

  const handleQueuing = (article) => {
    // Remove from unprocessed
    setUnprocessed((current) => current.filter((item) => item.id !== article.id));

    // Add to queue
    setQueue((current) => [...current, article]);
  };

  const handleRemoveFromQueue = (article) => {
    setQueue((current) => current.filter((item) => item.id !== article.id));

    // Put it back into unprocessed
    setUnprocessed((current) => [article, ...current]);
  };

  const handleEdit = async (article) => {
    try {
      console.log(article);
      await api.editUnprocessed(article);
      const fetchedUprocessed = await api.getUnprocessed();
      setUnprocessed(Array.isArray(fetchedUprocessed) ? fetchedUprocessed : []);
    } catch (e) {
      console.log("couldn't edit", e.message);
    }
  };

  const handleSaveProcessedCategory = async ({ id, category }) => {
    const res = await api.updateProcessedCategory(id, category);
    const nextCategory = res?.category || category;

    setProcessed((current) =>
      current.map((item) =>
        String(item.id) === String(id) ? { ...item, category: nextCategory } : item,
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
   * PROCESSING
   * --------------------------------------------------
   */

  const handleProcessAll = async () => {
    if (isProcessing || queue.length === 0) return;

    try {
      setIsProcessing(true);
      const result = await api.process(queue);
      const processedKeys = new Set(
        (result?.processedItems || []).map(
          (item) => `${String(item.id)}\u0000${String(item.source || "")}`,
        ),
      );
      setQueue((current) =>
        current.filter(
          (article) =>
            !processedKeys.has(
              `${String(article.id)}\u0000${String(article.source || "")}`,
            ),
        ),
      );
      const [fetchedUprocessed, fetchedProcessed] = await Promise.all([
        api.getUnprocessed(),
        api.getProcessed(),
      ]);
      setUnprocessed(Array.isArray(fetchedUprocessed) ? fetchedUprocessed : []);
      setProcessed(Array.isArray(fetchedProcessed) ? fetchedProcessed : []);
    } catch (error) {
      console.error("Processing failed:", error);
    } finally {
      setIsProcessing(false);
    }
  };

  /*
   * --------------------------------------------------
   * UI
   * --------------------------------------------------
   */

  return (
    <div className="min-h-screen bg-zinc-950 text-zinc-100">
      <div className="mx-auto max-w-[1800px] px-6 py-6">
        {/* ================= HEADER ================= */}

        <motion.header
          initial={{ opacity: 0, y: -10 }}
          animate={{ opacity: 1, y: 0 }}
          className="mb-6 flex items-center justify-between"
        >
          <div>
            <h1 className="text-2xl font-semibold tracking-tight">
              Telegram Scraper
            </h1>

            <p className="mt-1 text-sm text-zinc-500">
              Scrape, review, process and publish your articles.
            </p>
          </div>

          <div className="flex items-center gap-3">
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

        <div className="mb-6 grid grid-cols-3 gap-4">
          <StatCard
            icon={<Inbox size={18} />}
            label="Unprocessed"
            value={unprocessed.length}
          />

          <StatCard
            icon={<ListTodo size={18} />}
            label="Queued"
            value={queue.length}
          />

          <StatCard
            icon={<CheckCircle2 size={18} />}
            label="Processed"
            value={processed.length}
          />
        </div>

        {/* ================= MAIN DASHBOARD ================= */}

        <div className="grid grid-cols-1 gap-5 xl:grid-cols-3">
          {/* ================= UNPROCESSED ================= */}

          <DashboardSection
            title="Unprocessed"
            count={unprocessed.length}
            description="Articles waiting to be reviewed."
          >
            <div className="space-y-3">
              <AnimatePresence mode="popLayout">
                {unprocessed.map((article) => (
                  <motion.div
                    key={article.id}
                    layout
                    initial={{ opacity: 0, scale: 0.97 }}
                    animate={{ opacity: 1, scale: 1 }}
                    exit={{
                      opacity: 0,
                      scale: 0.97,
                      x: -20,
                    }}
                    transition={{ duration: 0.2 }}
                  >
                    <UnprocessedCard
                      article={article}
                      onProcess={() => handleQueuing(article)}
                      onEdit={() => {
                        setSelectedArticle(article);
                        setPanelOpen(true);
                      }}
                    />
                  </motion.div>
                ))}
              </AnimatePresence>

              {unprocessed.length === 0 && (
                <EmptyState
                  icon={<Inbox size={22} />}
                  text="No unprocessed articles"
                />
              )}
            </div>
          </DashboardSection>

          {/* ================= QUEUE ================= */}

          <DashboardSection
            title="Processing Queue"
            count={queue.length}
            description="Articles waiting to be processed."
            action={
              <button
                onClick={handleProcessAll}
                disabled={queue.length === 0 || isProcessing}
                className="flex items-center gap-2 rounded-md bg-white px-3 py-1.5 text-xs font-medium text-black transition hover:bg-zinc-200 disabled:cursor-not-allowed disabled:opacity-40"
              >
                {isProcessing && <RefreshCw size={13} className="animate-spin" />}

                {isProcessing ? "Processing..." : "Process All"}
              </button>
            }
          >
            <div className="space-y-3">
              <AnimatePresence mode="popLayout">
                {queue.map((article, index) => (
                  <motion.div
                    key={article.id}
                    layout
                    initial={{
                      opacity: 0,
                      x: -20,
                    }}
                    animate={{
                      opacity: 1,
                      x: 0,
                    }}
                    exit={{
                      opacity: 0,
                      x: 20,
                    }}
                  >
                    <QueueCard
                      article={article}
                      position={index + 1}
                      onRemove={() => handleRemoveFromQueue(article)}
                      onEdit={() => {
                        setSelectedArticle(article);
                        setPanelOpen(true);
                      }}
                    />
                  </motion.div>
                ))}
              </AnimatePresence>

              {queue.length === 0 && (
                <EmptyState icon={<ListTodo size={22} />} text="Queue is empty" />
              )}
            </div>
          </DashboardSection>

          {/* ================= PROCESSED ================= */}

          <DashboardSection
            title="Processed"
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
                    key={article.id}
                    layout
                    initial={{
                      opacity: 0,
                      y: 10,
                    }}
                    animate={{
                      opacity: 1,
                      y: 0,
                    }}
                    exit={{
                      opacity: 0,
                      scale: 0.97,
                    }}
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
                  text="No processed articles"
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

function DashboardSection({ title, count, description, action, children }) {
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

      {/* Cards */}

      <div className="max-h-[calc(100vh-250px)] overflow-y-auto p-3">{children}</div>
    </section>
  );
}

function StatCard({ icon, label, value }) {
  return (
    <motion.div whileHover={{ y: -2 }} className="rounded-xl border border-zinc-800 bg-zinc-900/40 p-4">
      <div className="flex items-center gap-3">
        <div className="flex h-9 w-9 items-center justify-center rounded-lg bg-zinc-800 text-zinc-400">
          {icon}
        </div>

        <div>
          <p className="text-xs text-zinc-500">{label}</p>

          <p className="mt-0.5 text-lg font-semibold">{value}</p>
        </div>
      </div>
    </motion.div>
  );
}

function EmptyState({ icon, text }) {
  return (
    <div className="flex min-h-[180px] flex-col items-center justify-center rounded-lg border border-dashed border-zinc-800 text-zinc-600">
      {icon}

      <p className="mt-2 text-xs">{text}</p>
    </div>
  );
}
