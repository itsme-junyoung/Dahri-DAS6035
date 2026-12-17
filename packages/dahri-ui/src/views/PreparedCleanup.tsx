import { useEffect, useRef, useState } from "react";
import { formatBytesSummaryKo } from "../components/steward/Sparkline";
import { dahriApi, DahriApiError } from "../lib/apiClient";
import type { PreparedCleanup, StewardInsightItem } from "../lib/types";
import { growthSources, isCache } from "./HomeRequests";
import { Measurement } from "./InsightEvidence";
import type { PersonalHomeProps } from "./PersonalHome";

interface Receipt {
  message: string;
  batch?: string;
  restoreCount?: number;
  checkHistory?: boolean;
  lookup?: boolean;
}

type Props = Pick<PersonalHomeProps, "onHistory" | "onRefresh"> & {
  setCommitting: (busy: boolean) => void;
};

// ConversationBody is keyed by thread. A refresh can replace the insight while
// the run is still in flight, so keep its receipt outside the evidence panel.
export function useStorageDecision(item: StewardInsightItem | undefined, disabled: boolean, props: Props) {
  const [offer, setOffer] = useState<PreparedCleanup | null>();
  const [issue, setIssue] = useState("");
  const [revision, setRevision] = useState(0);
  const [receipt, setReceipt] = useState<Receipt>();
  const running = useRef(false);
  const growth = item?.kind === "growth_spike";
  const linked = growth && item.subject_id.startsWith("path:") && growthSources(item).length > 0;
  const source = item && !item.is_synthetic && (isCache(item) || linked)
    && ["new", "queued", "notified", "seen"].includes(item.status) ? item.id : undefined;

  useEffect(() => {
    if (!source || receipt) return;
    let current = true;
    setOffer(undefined);
    setIssue("");
    void dahriApi.prepareCleanup(source).then(value => {
      if (current) setOffer(value?.preview?.available && value.items.length ? value : null);
    }).catch(() => {
      if (current) setIssue("정리할 대상을 확인하지 못했어요.");
    });
    return () => { current = false; };
  }, [source, revision, receipt]);

  const expires = offer ? Date.parse(offer.preview.nonce_expires_at) : 0;
  useEffect(() => {
    if (!offer || receipt) return;
    const timer = window.setTimeout(() => setIssue("시간이 지나 정리할 대상을 다시 확인해야 해요."),
      Math.max(0, expires - Date.now()));
    return () => window.clearTimeout(timer);
  }, [expires, offer, receipt]);

  async function decide(action: "run" | "dismiss" | "undo" | "lookup") {
    if (disabled || running.current || !offer) return;
    const { insight_id, items, preview } = offer;
    if (action === "run" && !(expires > Date.now())) {
      setIssue("정리할 대상을 다시 확인해야 해요.");
      return;
    }
    running.current = true;
    props.setCommitting(true);
    try {
      if (action === "undo" && receipt?.batch) {
        const result = await dahriApi.undoBatch(receipt.batch);
        const restored = result.batch_id === receipt.batch && result.status === "ROLLED_BACK" &&
          result.restored_count === receipt.restoreCount && (result.conflicts?.length ?? 0) === 0;
        setReceipt(restored ? { message: `캐시 ${result.restored_count}개를 원래 위치로 되돌렸어요.` }
          : { message: "복원 결과를 확인해 주세요.", checkHistory: true, batch: receipt.batch });
      } else if (action === "dismiss") {
        const updated = await dahriApi.applyStewardInsightAction(insight_id, { action: "dismiss" });
        if (updated.id !== insight_id || updated.status !== "dismissed") throw new Error("Dismissal not confirmed");
        setReceipt({ message: "캐시를 그대로 뒀어요." });
      } else if (action === "run" || action === "lookup") {
        const { recipe_id, preview_hash, nonce, run_id } = preview;
        const result = action === "run" ? await dahriApi.runStewardRecipe(recipe_id, {
          insight_id, item_keys: items.map(row => row.key), preview_hash, nonce,
        }) : run_id && await dahriApi.cleanupResult(run_id);
        if (!result || result.id !== run_id || result.recipe_id !== recipe_id || result.preview_hash !== preview_hash) {
          setReceipt({ message: "작업 결과를 확인하지 못했어요.", lookup: !!run_id });
        } else if (result.status === "running") {
          setReceipt({ message: "아직 정리하고 있어요.", lookup: true });
        } else if (result.status !== "succeeded") {
          setReceipt({ message: "정리 완료를 확인하지 못했어요.", checkHistory: recipe_id === "path_quarantine" });
        } else if (recipe_id === "path_quarantine") {
          setReceipt(result.batch_id
            ? { message: `캐시 ${items.length}개를 비웠어요.`, batch: result.batch_id, restoreCount: items.length }
            : { message: "정리 내역을 확인해 주세요.", checkHistory: true });
        } else {
          setReceipt({ message: `Docker 빌드 캐시 ${items.length}개를 삭제했어요.` });
        }
      }
      props.onRefresh();
    } catch (error) {
      if (action === "dismiss") setIssue("제안을 닫지 못했어요.");
      else if (action === "run" && error instanceof DahriApiError && error.status === 409) {
        setIssue("정리할 대상이 달라졌어요.");
      } else if (action === "undo") {
        setReceipt({ message: "작업 결과를 확인하지 못했어요.", checkHistory: true, batch: receipt?.batch });
      } else {
        setReceipt({ message: "작업 결과를 확인하지 못했어요.", lookup: !!preview.run_id });
      }
    } finally {
      running.current = false;
      props.setCommitting(false);
    }
  }

  if (receipt) return { result: <>
    <h2>{receipt.message}</h2>
    <div className="talk-actions">
      {receipt.restoreCount && <button disabled={disabled} onClick={() => void decide("undo")}>원래 위치로 복원</button>}
      {receipt.lookup && <button disabled={disabled} onClick={() => void decide("lookup")}>작업 결과 확인</button>}
      {receipt.checkHistory && <button onClick={() => props.onHistory(receipt.batch)}>정리 내역 보기</button>}
    </div>
  </> };
  if (growth && growthSources(item).length && (!source || offer === null)) {
    return { decision: <details className="cleanup-targets evidence"><summary>측정 기록 보기</summary>
      <Measurement item={item} /></details> };
  }
  if (!source || !item) return {};
  if (issue || (offer && !(expires > Date.now()))) return { decision: <p role="alert">
    {issue || "정리할 대상을 다시 확인해야 해요."}{" "}
    <button disabled={disabled} onClick={() => setRevision(n => n + 1)}>다시 확인</button>
  </p> };
  if (!offer) return { decision: growth ? <p role="status">정리할 대상을 확인하고 있어요.</p> :
    offer === null ? <><h2>{item.title_ko}</h2><p>지금은 따로 정리할 캐시가 없어요.</p></> :
    <h2>캐시를 확인하고 있어요.</h2> };

  const { preview, items } = offer;
  const store = preview.recipe_id === "path_quarantine";
  const current = new Map(preview.preview_items?.map(row => [row.path, row.bytes]));
  const size = store ? [...current.values()].reduce((sum, bytes) => sum + bytes, 0) : preview.estimated_reclaim_bytes;
  const sizeText = size ? ` · ${formatBytesSummaryKo(size, "iec")}` : "";
  const names = items.slice(0, 2).map(row => row.label).join(", ");
  const summary = store && names.length < 46 ? names + (items.length > 2 ? ` 외 ${items.length - 2}개` : "") : "정리할 항목";
  const question = store ? `프로젝트 캐시 ${items.length}개를 비울까요?` :
    `Docker 빌드 캐시 ${items.length}개를 영구 삭제할까요?`;
  return { decision: <>
    {growth ? <p>{question}</p> : <h2>{question}</h2>}
    <details className="cleanup-targets">
      <summary>{summary}{sizeText}</summary>
      <ul>{items.map(row => {
        const bytes = row.path ? current.get(row.path) : row.bytes;
        return <li key={row.key}>
          <div>{row.path || row.label}
            {(!store || item.payload?.personal_topic === "mole_growth") && <small>{row.evidence_ko}</small>}
          </div>
          {bytes != null && <span>{formatBytesSummaryKo(bytes, "iec")}</span>}
        </li>;
      })}</ul>
      {growth && <div className="evidence"><Measurement item={item} /></div>}
    </details>
    <div className="cleanup-actions">
      <button className={store ? "talk-primary" : "talk-primary permanent"} disabled={disabled} onClick={() => void decide("run")}>
        {store ? "비우기" : `캐시 ${items.length}개 삭제`}</button>
      <button disabled={disabled} onClick={() => void decide("dismiss")}>그대로 두기</button>
    </div>
  </> };
}
