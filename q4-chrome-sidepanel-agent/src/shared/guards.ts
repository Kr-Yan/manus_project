import type { PlanStep, RunStatus } from './types';

export interface MinimalSender {
  id?: string;
  url?: string;
  origin?: string;
  tab?: { id?: number };
}

/**
 * Strictly validates that a runtime message or port originates from a trusted
 * chrome-extension://<self> page (native Side Panel OR standalone extension tab),
 * while rejecting web content scripts (whose sender.url/origin is http(s)://) and
 * external extensions without using naive startsWith.
 */
export function isTrustedExtensionPageSender(
  sender: MinimalSender | undefined,
  runtimeId: string
): boolean {
  if (!sender || !runtimeId || sender.id !== runtimeId) {
    return false;
  }
  const rawUrl = sender.url || sender.origin;
  if (!rawUrl) {
    return false;
  }
  try {
    const parsed = new URL(rawUrl);
    return parsed.protocol === 'chrome-extension:' && parsed.hostname === runtimeId;
  } catch {
    return false;
  }
}

/**
 * Maps executed step completion count onto the high-level Plan Preview checklist.
 * Guarantees the final plan item never flips to "done" prematurely while the run
 * is still executing or awaiting human approval.
 */
export function computePlanStatuses(
  plan: PlanStep[],
  completedSteps: number,
  runStatus: RunStatus
): PlanStep[] {
  if (plan.length === 0) return [];
  const maxDoneIdx =
    runStatus === 'completed'
      ? plan.length
      : Math.max(0, Math.min(plan.length - 1, completedSteps));

  return plan.map((item, idx) => {
    let status: PlanStep['status'] = 'pending';
    if (idx < maxDoneIdx) {
      status = 'done';
    } else if (idx === maxDoneIdx && runStatus === 'awaiting_approval') {
      status = 'awaiting_approval';
    } else if (idx === maxDoneIdx && (runStatus === 'running' || runStatus === 'planning')) {
      status = 'running';
    } else if (idx === maxDoneIdx && runStatus === 'failed') {
      status = 'failed';
    } else if (idx === maxDoneIdx && runStatus === 'stopped') {
      status = 'rejected';
    }
    return { ...item, status };
  });
}
