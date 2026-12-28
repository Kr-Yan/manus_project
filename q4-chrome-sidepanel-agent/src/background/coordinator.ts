import { computePlanStatuses } from '../shared/guards';
import { checkUrlAccess, classifyActionRisk, parseSafeHttpUrl } from '../shared/policy';
import { generateNonce, truncateText, validateUserPrompt } from '../shared/sanitizer';
import type {
  ActiveTabContext,
  AgentAction,
  AgentError,
  AgentSettings,
  BackgroundToContentMessage,
  ContentActionResult,
  ErrorCode,
  ExecutedStep,
  PageSnapshot,
  PendingApproval,
  RunState,
  SnapshotElement,
  TabInfoSummary,
  TargetFingerprint,
} from '../shared/types';
import { requestNextAction } from './llm-client';
import { loadRunState, loadSettings, saveRunState } from './storage';

const STEP_TIMEOUT_MS = 15_000;
const NAV_WAIT_MS = 5_000;

/**
 * Constant-time UTF-8 byte comparison for approval tokens (I2).
 */
export function constantTimeEqual(a: string, b: string): boolean {
  const enc = new TextEncoder();
  const bufA = enc.encode(a);
  const bufB = enc.encode(b);
  const maxLen = Math.max(bufA.length, bufB.length);
  let diff = bufA.length ^ bufB.length;
  for (let i = 0; i < maxLen; i++) {
    diff |= (bufA[i] ?? 0) ^ (bufB[i] ?? 0);
  }
  return diff === 0;
}

function createEmptyState(maxSteps = 12): RunState {
  return {
    runId: null,
    status: 'idle',
    prompt: '',
    boundTabId: null,
    activeTab: {
      tabId: null,
      title: 'No active web tab',
      url: '',
      hostname: '',
      allowed: false,
      reason: 'Open an http(s) webpage to begin.',
    },
    plan: [],
    steps: [],
    pendingApproval: null,
    finalAnswer: '',
    error: null,
    startedAt: null,
    finishedAt: null,
    maxSteps,
  };
}

function describeActionTarget(action: AgentAction, el?: SnapshotElement): string {
  switch (action.type) {
    case 'read_page':
      return 'Current page snapshot';
    case 'find_text':
      return `Search "${truncateText(action.query, 40)}"`;
    case 'scroll':
      return `Scroll ${action.direction}`;
    case 'click':
      return el ? `<${el.tag}> "${truncateText(el.text || el.ariaLabel || el.id, 48)}"` : action.targetId;
    case 'fill':
      return el
        ? `<${el.tag}> "${truncateText(el.ariaLabel || el.placeholder || el.name || el.id, 36)}" = "${truncateText(action.value, 32)}"`
        : `${action.targetId} = "${truncateText(action.value, 32)}"`;
    case 'select_option':
      return el ? `<select> "${truncateText(el.ariaLabel || el.name || el.id, 36)}" -> "${action.value}"` : action.targetId;
    case 'press_key':
      return `Key "${action.key}"${action.targetId ? ` on ${action.targetId}` : ''}`;
    case 'tab_list':
      return 'List open tabs';
    case 'tab_switch':
      return `Switch to tab #${action.tabId}`;
    case 'tab_open':
      return `Open ${truncateText(action.url, 64)}`;
    case 'tab_close':
      return `Close tab #${action.tabId}`;
    case 'finish':
      return 'Finish task';
  }
}

export class RunCoordinator {
  private state: RunState = createEmptyState();
  private epoch = 0;
  private startReservationEpoch: number | null = null;
  private approvalReservationEpoch: number | null = null;
  private activeLoopEpoch: number | null = null;
  private abortController: AbortController | null = null;
  private currentNonce = generateNonce();
  private lastSnapshot: PageSnapshot | null = null;
  private listeners = new Set<(state: RunState) => void>();
  private initialized = false;

  async init(): Promise<void> {
    if (this.initialized) return;
    this.initialized = true;
    const saved = await loadRunState();
    if (saved) {
      this.state = saved;
      // If SW restarted while mid-loop without pending approval, mark recoverable stopped state
      if (this.state.status === 'running' || this.state.status === 'planning') {
        this.state.status = 'stopped';
        this.state.error = {
          code: 'STOPPED_BY_USER',
          message: 'Service worker restarted mid-run. Click Retry to resume cleanly.',
        };
        await saveRunState(this.state);
      }
    }
  }

  subscribe(fn: (state: RunState) => void): () => void {
    this.listeners.add(fn);
    return () => this.listeners.delete(fn);
  }

  private async commit(): Promise<void> {
    await saveRunState(this.state);
    const snapshot = structuredClone(this.state);
    for (const listener of this.listeners) {
      try {
        listener(snapshot);
      } catch {
        // ignore disconnected port
      }
    }
  }

  async resolveActiveTab(preferredTabId?: number): Promise<ActiveTabContext> {
    const settings = await loadSettings();
    let tab: chrome.tabs.Tab | undefined;

    if (typeof preferredTabId === 'number' && Number.isInteger(preferredTabId) && preferredTabId > 0) {
      try {
        tab = await chrome.tabs.get(preferredTabId);
      } catch {
        tab = undefined;
      }
    }

    if (!tab) {
      const activeTabs = await chrome.tabs.query({ active: true, lastFocusedWindow: true });
      tab = activeTabs.find((t) => t.url && !t.url.startsWith('chrome-extension://'));
    }

    if (!tab) {
      const allTabs = await chrome.tabs.query({ lastFocusedWindow: true });
      tab = allTabs.find((t) => {
        if (!t.url) return false;
        return parseSafeHttpUrl(t.url).ok;
      });
    }

    if (!tab || typeof tab.id !== 'number') {
      return {
        tabId: null,
        title: 'No active web tab',
        url: '',
        hostname: '',
        allowed: false,
        reason: 'Open an http:// or https:// webpage to run the agent.',
      };
    }

    const url = tab.url ?? '';
    const check = checkUrlAccess(url, settings.blockedDomains);
    return {
      tabId: tab.id,
      title: truncateText(tab.title || '(Untitled)', 100),
      url,
      hostname: check.hostname,
      allowed: check.allowed,
      ...(check.reason ? { reason: check.reason } : {}),
    };
  }

  async getState(preferredTabId?: number): Promise<RunState> {
    await this.init();
    if (this.state.status === 'idle' || this.state.status === 'completed' || this.state.status === 'failed' || this.state.status === 'stopped') {
      this.state.activeTab = await this.resolveActiveTab(preferredTabId ?? this.state.boundTabId ?? undefined);
    }
    return structuredClone(this.state);
  }

  async refreshActiveTabContext(preferredTabId?: number): Promise<void> {
    await this.init();
    if (
      this.startReservationEpoch !== null ||
      this.activeLoopEpoch !== null ||
      this.state.status === 'awaiting_approval'
    ) {
      return;
    }
    this.state.activeTab = await this.resolveActiveTab(preferredTabId);
    await this.commit();
  }

  async handleTabRemoved(closedTabId: number): Promise<void> {
    await this.init();
    if (
      this.state.boundTabId === closedTabId &&
      (this.state.status === 'planning' || this.state.status === 'running' || this.state.status === 'awaiting_approval')
    ) {
      this.epoch += 1;
      this.abortController?.abort();
      this.abortController = null;
      this.startReservationEpoch = null;
      this.approvalReservationEpoch = null;
      this.activeLoopEpoch = null;
      this.state.status = 'failed';
      this.state.pendingApproval = null;
      this.state.finishedAt = Date.now();
      this.state.error = {
        code: 'TAB_CLOSED',
        message: `Target tab #${closedTabId} was closed during execution.`,
      };
      await this.commit();
    }
  }

  async resetRun(preferredTabId?: number): Promise<RunState> {
    await this.init();
    await this.stopRunInternal(false);
    const settings = await loadSettings();
    const activeTab = await this.resolveActiveTab(preferredTabId);
    this.state = {
      ...createEmptyState(settings.maxSteps),
      activeTab,
    };
    this.lastSnapshot = null;
    await this.commit();
    return structuredClone(this.state);
  }

  async stopRun(): Promise<RunState> {
    await this.init();
    await this.stopRunInternal(true);
    return structuredClone(this.state);
  }

  private async stopRunInternal(markStopped: boolean): Promise<void> {
    const prevTabId = this.state.boundTabId;
    this.epoch += 1;
    this.abortController?.abort();
    this.abortController = null;
    this.startReservationEpoch = null;
    this.approvalReservationEpoch = null;
    this.activeLoopEpoch = null;

    if (prevTabId !== null) {
      await this.tryClearHighlight(prevTabId);
    }

    if (markStopped && (this.state.status === 'planning' || this.state.status === 'running' || this.state.status === 'awaiting_approval')) {
      this.state.status = 'stopped';
      this.state.pendingApproval = null;
      this.state.finishedAt = Date.now();
      this.state.error = {
        code: 'STOPPED_BY_USER',
        message: 'Execution stopped by user.',
      };
      for (const p of this.state.plan) {
        if (p.status === 'running' || p.status === 'awaiting_approval') {
          p.status = 'failed';
        }
      }
      await this.commit();
    }
  }

  async startRun(rawPrompt: unknown, preferredTabId?: number): Promise<{ ok: true; state: RunState } | { ok: false; error: AgentError }> {
    if (this.hasActiveReservationOrState()) {
      return {
        ok: false,
        error: { code: 'RUN_BUSY', message: 'An agent run is already active or starting. Stop or resolve it first.' },
      };
    }

    const promptCheck = validateUserPrompt(rawPrompt);
    if (!promptCheck.ok) {
      return {
        ok: false,
        error: { code: 'INVALID_INPUT', message: promptCheck.error },
      };
    }

    this.epoch += 1;
    const myEpoch = this.epoch;
    this.startReservationEpoch = myEpoch;

    try {
      await this.init();
      if (myEpoch !== this.epoch) {
        return { ok: false, error: { code: 'STOPPED_BY_USER', message: 'Run was cancelled before starting.' } };
      }
      // Re-check persisted state in case SW just woke up with an active approval gate
      if (this.isStateBusy()) {
        return {
          ok: false,
          error: { code: 'RUN_BUSY', message: 'An agent run is already active. Stop or resolve it first.' },
        };
      }

      const settings = await loadSettings();
      if (myEpoch !== this.epoch) {
        return { ok: false, error: { code: 'STOPPED_BY_USER', message: 'Run was cancelled before starting.' } };
      }
      if (!settings.apiKey.trim()) {
        return {
          ok: false,
          error: {
            code: 'LLM_NOT_CONFIGURED',
            message: 'Please configure your API key in Settings before running a task.',
          },
        };
      }

      const activeTab = await this.resolveActiveTab(preferredTabId);
      if (myEpoch !== this.epoch) {
        return { ok: false, error: { code: 'STOPPED_BY_USER', message: 'Run was cancelled before starting.' } };
      }
      if (activeTab.tabId === null || !activeTab.allowed) {
        return {
          ok: false,
          error: {
            code: 'RESTRICTED_PAGE',
            message: activeTab.reason || 'Current tab is restricted and cannot be controlled.',
          },
        };
      }

      const runId = `run_${Date.now()}_${generateNonce().slice(0, 6)}`;
      this.currentNonce = generateNonce();
      this.lastSnapshot = null;
      this.abortController = new AbortController();

      this.state = {
        runId,
        status: 'planning',
        prompt: promptCheck.value,
        boundTabId: activeTab.tabId,
        activeTab,
        plan: [],
        steps: [],
        pendingApproval: null,
        finalAnswer: '',
        error: null,
        startedAt: Date.now(),
        finishedAt: null,
        maxSteps: settings.maxSteps,
      };
      // Atomically hand off reservation to activeLoopEpoch before persisting/driving
      this.activeLoopEpoch = myEpoch;
      this.startReservationEpoch = null;
      await this.commit();

      if (myEpoch !== this.epoch) {
        if (this.activeLoopEpoch === myEpoch) {
          this.activeLoopEpoch = null;
        }
        return { ok: false, error: { code: 'STOPPED_BY_USER', message: 'Run was stopped.' } };
      }

      void this.driveLoop(myEpoch, runId, settings);
      return { ok: true, state: structuredClone(this.state) };
    } finally {
      if (this.startReservationEpoch === myEpoch) {
        this.startReservationEpoch = null;
      }
    }
  }

  async resolveApproval(params: {
    runId: string;
    stepId: string;
    token: string;
    approved: boolean;
  }): Promise<{ ok: true; state: RunState } | { ok: false; error: AgentError }> {
    if (this.approvalReservationEpoch !== null || this.activeLoopEpoch !== null) {
      return {
        ok: false,
        error: { code: 'INVALID_APPROVAL', message: 'Approval is already being processed.' },
      };
    }
    this.epoch += 1;
    const myEpoch = this.epoch;
    this.approvalReservationEpoch = myEpoch;

    try {
      await this.init();
      if (myEpoch !== this.epoch) {
        return { ok: false, error: { code: 'INVALID_APPROVAL', message: 'Approval interrupted.' } };
      }

      // I1: validate approval token atomically before any side effects
      const pending = this.state.pendingApproval;
      if (
        this.state.status !== 'awaiting_approval' ||
        !pending ||
        pending.runId !== params.runId ||
        pending.stepId !== params.stepId ||
        !constantTimeEqual(pending.token, params.token)
      ) {
        return {
          ok: false,
          error: { code: 'INVALID_APPROVAL', message: 'Approval token is invalid, expired, or already used.' },
        };
      }

      // Consume pendingApproval atomically (one-time use)
      const approvedItem: PendingApproval = pending;
      this.state.pendingApproval = null;

      const stepRecord = this.state.steps.find((s) => s.stepId === approvedItem.stepId);
      if (!params.approved) {
        if (stepRecord) {
          stepRecord.status = 'rejected';
          stepRecord.resultSummary = 'Rejected by user at high-risk confirmation gate.';
          stepRecord.finishedAt = Date.now();
        }
        if (this.state.boundTabId !== null) {
          await this.tryClearHighlight(this.state.boundTabId);
        }
        this.state.status = 'stopped';
        this.state.finishedAt = Date.now();
        this.state.error = {
          code: 'STOPPED_BY_USER',
          message: 'High-risk action rejected by user. Execution stopped safely with zero side effects.',
        };
        await this.commit();
        return { ok: true, state: structuredClone(this.state) };
      }

      const settings = await loadSettings();
      if (myEpoch !== this.epoch) {
        return { ok: false, error: { code: 'STOPPED_BY_USER', message: 'Run stopped before resuming.' } };
      }
      this.abortController = new AbortController();
      this.state.status = 'running';
      if (stepRecord) {
        stepRecord.status = 'running';
      }
      this.activeLoopEpoch = myEpoch;
      this.approvalReservationEpoch = null;
      await this.commit();

      void this.resumeAfterApproval(myEpoch, approvedItem, settings);
      return { ok: true, state: structuredClone(this.state) };
    } finally {
      if (this.approvalReservationEpoch === myEpoch) {
        this.approvalReservationEpoch = null;
      }
    }
  }

  private async resumeAfterApproval(myEpoch: number, approved: PendingApproval, settings: AgentSettings): Promise<void> {
    if (this.activeLoopEpoch !== myEpoch || myEpoch !== this.epoch) return;
    let targetChanged = false;
    try {
      const stepRecord = this.state.steps.find((s) => s.stepId === approved.stepId);
      // Enforce tab binding before executing approved action
      if (approved.boundTabId !== null && this.state.boundTabId !== approved.boundTabId) {
        targetChanged = true;
        if (stepRecord) {
          stepRecord.status = 'failed';
          stepRecord.errorCode = 'TARGET_CHANGED';
          stepRecord.resultSummary = 'Bound tab changed before approved action could run.';
          stepRecord.finishedAt = Date.now();
        }
        await this.failRun('TARGET_CHANGED', 'Target tab changed during approval wait. Aborted safely.');
        return;
      }

      const outcome = await this.executeValidatedAction(approved.action, approved.stepNumber, settings, {
        approved: true,
        expectedFingerprint: approved.targetFingerprint,
      });
      if (myEpoch !== this.epoch) return;

      if (stepRecord) {
        stepRecord.status = outcome.ok ? 'done' : 'failed';
        stepRecord.resultSummary = outcome.summary;
        stepRecord.errorCode = outcome.errorCode;
        stepRecord.finishedAt = Date.now();
        stepRecord.tabId = this.state.boundTabId ?? undefined;
        stepRecord.url = this.state.activeTab.url;
      }
      if (!outcome.ok && outcome.errorCode === 'TARGET_CHANGED') {
        targetChanged = true;
        await this.failRun('TARGET_CHANGED', outcome.summary);
        return;
      }
      this.syncPlanProgress();
      await this.commit();
    } catch (err) {
      if (myEpoch !== this.epoch) return;
      await this.failRun('ACTION_FAILED', err instanceof Error ? err.message : 'Unexpected failure executing approved step.');
      return;
    } finally {
      // Only release lock if we are NOT handing off directly to driveLoop or if run ended/superseded
      if (targetChanged || myEpoch !== this.epoch || this.state.status !== 'running') {
        if (this.activeLoopEpoch === myEpoch) {
          this.activeLoopEpoch = null;
        }
      }
    }

    if (!targetChanged && myEpoch === this.epoch && this.activeLoopEpoch === myEpoch && this.state.runId) {
      await this.driveLoop(myEpoch, this.state.runId, settings);
    }
  }

  private syncPlanProgress(): void {
    const completed = this.state.steps.filter((s) => s.status === 'done').length;
    this.state.plan = computePlanStatuses(this.state.plan, completed, this.state.status);
  }

  private async failRun(code: ErrorCode, message: string): Promise<void> {
    if (this.state.boundTabId !== null) {
      await this.tryClearHighlight(this.state.boundTabId);
    }
    this.state.status = 'failed';
    this.state.pendingApproval = null;
    this.state.finishedAt = Date.now();
    this.state.error = { code, message };
    await this.commit();
  }

  private async driveLoop(myEpoch: number, runId: string, settings: AgentSettings): Promise<void> {
    if (this.activeLoopEpoch !== myEpoch || myEpoch !== this.epoch) return;

    try {
      while (myEpoch === this.epoch && this.state.runId === runId) {
        const stepNumber = this.state.steps.length + 1;
        if (stepNumber > settings.maxSteps) {
          await this.failRun(
            'MAX_STEPS_EXCEEDED',
            `Reached the configured maximum of ${settings.maxSteps} steps without finishing.`
          );
          return;
        }

        // Refresh bound tab context and snapshot
        const tabCtx = await this.resolveActiveTab(this.state.boundTabId ?? undefined);
        if (myEpoch !== this.epoch) return;
        this.state.activeTab = tabCtx;

        let snapshot: PageSnapshot | null = null;
        if (tabCtx.tabId !== null && tabCtx.allowed) {
          this.state.boundTabId = tabCtx.tabId;
          const cap = await this.captureTabSnapshot(tabCtx.tabId);
          if (myEpoch !== this.epoch) return;
          if (cap.ok && cap.snapshot) {
            snapshot = cap.snapshot;
            this.lastSnapshot = snapshot;
          }
        }

        const tabs = await this.listTabsSummary(settings.blockedDomains);
        if (myEpoch !== this.epoch) return;

        // Ask real LLM for next action
        const llmRes = await requestNextAction({
          settings,
          userPrompt: this.state.prompt,
          stepNumber,
          nonce: this.currentNonce,
          snapshot,
          tabs,
          history: this.state.steps,
          signal: this.abortController?.signal,
        });

        if (myEpoch !== this.epoch) return;
        if (!llmRes.ok) {
          if (llmRes.errorCode === 'STOPPED_BY_USER') return;
          await this.failRun(llmRes.errorCode, llmRes.message);
          return;
        }

        const { thought, plan, action } = llmRes.response;
        if (plan && plan.length > 0 && (this.state.plan.length === 0 || stepNumber === 1)) {
          this.state.plan = plan.map((desc, idx) => ({
            index: idx + 1,
            description: desc,
            status: idx === 0 ? 'running' : 'pending',
          }));
        }

        // Handle finish cleanly
        if (action.type === 'finish') {
          if (this.state.boundTabId !== null) {
            await this.tryClearHighlight(this.state.boundTabId);
          }
          const stepId = `step_${stepNumber}`;
          this.state.steps.push({
            stepId,
            stepNumber,
            action,
            thought,
            risk: 'safe',
            status: 'done',
            targetSummary: 'Complete task',
            resultSummary: action.summary,
            startedAt: Date.now(),
            finishedAt: Date.now(),
            tabId: this.state.boundTabId ?? undefined,
            url: this.state.activeTab.url,
          });
          for (const p of this.state.plan) p.status = 'done';
          this.state.status = 'completed';
          this.state.finalAnswer = action.summary;
          this.state.finishedAt = Date.now();
          await this.commit();
          return;
        }

        // Deterministic policy & risk evaluation BEFORE any side effect (I1)
        const targetId = 'targetId' in action ? action.targetId : undefined;
        const targetEl = targetId && snapshot ? snapshot.elements.find((e) => e.id === targetId) : undefined;
        const risk = classifyActionRisk(action, targetEl, this.state.activeTab.url, settings.confirmMedium);
        const stepId = `step_${stepNumber}`;
        const targetSummary = describeActionTarget(action, targetEl);

        // Hard-blocked actions (e.g. sensitive field fill or invalid protocol)
        if (risk.blocked) {
          this.state.steps.push({
            stepId,
            stepNumber,
            action,
            thought,
            risk: risk.level,
            riskReason: risk.reason,
            status: 'failed',
            targetSummary,
            resultSummary: `Blocked by safety policy: ${risk.reason}`,
            errorCode: action.type === 'fill' ? 'SENSITIVE_FIELD_BLOCKED' : 'INVALID_URL',
            startedAt: Date.now(),
            finishedAt: Date.now(),
            tabId: this.state.boundTabId ?? undefined,
            url: this.state.activeTab.url,
          });
          await this.commit();
          continue; // Let planner know it was blocked and adjust or finish
        }

        // High-risk (or medium when confirmMedium=true): pause at human confirmation gate
        if (risk.requiresApproval) {
          if (targetId && this.state.boundTabId !== null) {
            await this.tryHighlightElement(this.state.boundTabId, targetId, stepNumber, 'Awaiting approval');
          }
          const approvalToken = generateNonce();
          const targetUrl = action.type === 'tab_open' ? action.url : this.state.activeTab.url;
          const parsedTarget = parseSafeHttpUrl(targetUrl);
          const targetFingerprint: TargetFingerprint | undefined =
            targetId && targetEl && snapshot
              ? {
                  documentId: snapshot.documentId,
                  url: snapshot.url,
                  targetId: targetEl.id,
                  tag: targetEl.tag,
                  type: targetEl.type ?? '',
                  text: targetEl.text,
                  ariaLabel: targetEl.ariaLabel ?? '',
                  href: targetEl.href ?? '',
                  name: targetEl.name ?? '',
                  formAction: targetEl.formAction ?? '',
                }
              : undefined;

          this.state.steps.push({
            stepId,
            stepNumber,
            action,
            thought,
            risk: risk.level,
            riskReason: risk.reason,
            status: 'awaiting_approval',
            targetSummary,
            startedAt: Date.now(),
            tabId: this.state.boundTabId ?? undefined,
            url: targetUrl,
          });
          this.state.status = 'awaiting_approval';
          this.state.pendingApproval = {
            token: approvalToken,
            runId,
            stepId,
            stepNumber,
            action,
            riskReason: risk.reason,
            targetSummary,
            targetUrl,
            targetHost: parsedTarget.ok ? parsedTarget.hostname : this.state.activeTab.hostname,
            boundTabId: this.state.boundTabId,
            ...(targetFingerprint ? { targetFingerprint } : {}),
            createdAt: Date.now(),
          };
          this.syncPlanProgress();
          await this.commit();
          return; // Pause loop until user approves or rejects
        }

        // Execute safe / approved medium step
        this.state.status = 'running';
        const stepRecord: ExecutedStep = {
          stepId,
          stepNumber,
          action,
          thought,
          risk: risk.level,
          riskReason: risk.reason,
          status: 'running',
          targetSummary,
          startedAt: Date.now(),
          tabId: this.state.boundTabId ?? undefined,
          url: this.state.activeTab.url,
        };
        this.state.steps.push(stepRecord);
        this.syncPlanProgress();
        await this.commit();

        const outcome = await this.executeValidatedAction(action, stepNumber, settings);
        if (myEpoch !== this.epoch) return;

        stepRecord.status = outcome.ok ? 'done' : 'failed';
        stepRecord.resultSummary = outcome.summary;
        stepRecord.errorCode = outcome.errorCode;
        stepRecord.finishedAt = Date.now();
        stepRecord.tabId = this.state.boundTabId ?? undefined;
        stepRecord.url = this.state.activeTab.url;
        this.syncPlanProgress();
        await this.commit();
      }
    } catch (err) {
      if (myEpoch !== this.epoch) return;
      await this.failRun('ACTION_FAILED', err instanceof Error ? err.message : 'Unexpected agent loop error.');
    } finally {
      // Epoch-owned lock release: a superseded loop can NEVER clear a newer epoch's activeLoopEpoch
      if (this.activeLoopEpoch === myEpoch) {
        this.activeLoopEpoch = null;
      }
    }
  }

  private async executeValidatedAction(
    action: AgentAction,
    stepNumber: number,
    settings: AgentSettings,
    guardOptions: { approved?: boolean; expectedFingerprint?: TargetFingerprint } = {}
  ): Promise<{ ok: boolean; summary: string; errorCode?: ErrorCode }> {
    // Tab-level actions run directly in Background SW
    if (action.type === 'tab_list') {
      const tabs = await this.listTabsSummary(settings.blockedDomains);
      const text = tabs.map((t) => `#${t.id}${t.active ? '*' : ''}: ${t.title} (${t.url})`).join('; ');
      return { ok: true, summary: `Open tabs (${tabs.length}): ${truncateText(text, 240)}` };
    }

    if (action.type === 'tab_switch') {
      try {
        const targetTab = await chrome.tabs.get(action.tabId);
        const access = checkUrlAccess(targetTab.url ?? '', settings.blockedDomains);
        if (!access.allowed) {
          return {
            ok: false,
            errorCode: 'RESTRICTED_PAGE',
            summary: `Cannot switch to restricted tab #${action.tabId}: ${access.reason}`,
          };
        }
        if (this.state.boundTabId !== null && this.state.boundTabId !== action.tabId) {
          await this.tryClearHighlight(this.state.boundTabId);
        }
        await chrome.tabs.update(action.tabId, { active: true });
        this.state.boundTabId = action.tabId;
        this.state.activeTab = await this.resolveActiveTab(action.tabId);
        await this.ensureContentScript(action.tabId);
        return {
          ok: true,
          summary: `Switched to tab #${action.tabId} ("${this.state.activeTab.title}").`,
        };
      } catch {
        return {
          ok: false,
          errorCode: 'TAB_CLOSED',
          summary: `Tab #${action.tabId} does not exist or was closed.`,
        };
      }
    }

    if (action.type === 'tab_open') {
      const access = checkUrlAccess(action.url, settings.blockedDomains);
      if (!access.allowed) {
        return {
          ok: false,
          errorCode: 'RESTRICTED_PAGE',
          summary: `Refused to open restricted URL: ${access.reason}`,
        };
      }
      if (this.state.boundTabId !== null) {
        await this.tryClearHighlight(this.state.boundTabId);
      }
      const created = await chrome.tabs.create({ url: action.url, active: true });
      if (typeof created.id !== 'number') {
        return { ok: false, errorCode: 'ACTION_FAILED', summary: 'Browser failed to create new tab.' };
      }
      await this.waitForTabComplete(created.id);
      this.state.boundTabId = created.id;
      this.state.activeTab = await this.resolveActiveTab(created.id);
      await this.ensureContentScript(created.id);
      return {
        ok: true,
        summary: `Opened tab #${created.id} at ${this.state.activeTab.url}.`,
      };
    }

    if (action.type === 'tab_close') {
      try {
        await chrome.tabs.remove(action.tabId);
        if (this.state.boundTabId === action.tabId) {
          this.state.boundTabId = null;
          this.state.activeTab = await this.resolveActiveTab();
          this.state.boundTabId = this.state.activeTab.tabId;
        }
        return { ok: true, summary: `Closed tab #${action.tabId}.` };
      } catch {
        return { ok: false, errorCode: 'TAB_CLOSED', summary: `Tab #${action.tabId} could not be closed.` };
      }
    }

    // DOM content actions require a bound allowed tab
    const tabId = this.state.boundTabId;
    if (tabId === null) {
      return { ok: false, errorCode: 'RESTRICTED_PAGE', summary: 'No bound http(s) tab is available.' };
    }

    let tabBefore: chrome.tabs.Tab;
    try {
      tabBefore = await chrome.tabs.get(tabId);
    } catch {
      return { ok: false, errorCode: 'TAB_CLOSED', summary: `Tab #${tabId} was closed.` };
    }

    const access = checkUrlAccess(tabBefore.url ?? '', settings.blockedDomains);
    if (!access.allowed) {
      return {
        ok: false,
        errorCode: 'RESTRICTED_PAGE',
        summary: access.reason || 'Current tab is restricted.',
      };
    }

    const ready = await this.ensureContentScript(tabId);
    if (!ready) {
      return {
        ok: false,
        errorCode: 'ACTION_FAILED',
        summary: 'Unable to inject content script into the target tab.',
      };
    }

    const urlBefore = tabBefore.url ?? '';
    if (guardOptions.expectedFingerprint && urlBefore !== guardOptions.expectedFingerprint.url) {
      return {
        ok: false,
        errorCode: 'TARGET_CHANGED',
        summary: 'Page URL changed before approved action executed. Aborted safely.',
      };
    }
    const res = await this.sendToContentWithTimeout(tabId, {
      type: 'EXECUTE_ACTION',
      action,
      stepNumber,
      ...(guardOptions.approved ? { approved: true } : {}),
      ...(guardOptions.expectedFingerprint ? { expectedFingerprint: guardOptions.expectedFingerprint } : {}),
    });

    // Lens A #2: if click/enter triggered a full page navigation, wait for load complete and reinject content.js
    if (action.type === 'click' || action.type === 'press_key') {
      const maybeNavigated = !res.ok || res.navigated;
      if (maybeNavigated) {
        await this.waitForTabComplete(tabId, 2_500);
        const tabAfter = await chrome.tabs.get(tabId).catch(() => null);
        if (tabAfter && tabAfter.url && tabAfter.url !== urlBefore) {
          this.state.activeTab = await this.resolveActiveTab(tabId);
          if (this.state.activeTab.allowed) {
            await this.ensureContentScript(tabId);
          }
          return {
            ok: true,
            summary: `Executed ${action.type} and navigated to ${tabAfter.url}.`,
          };
        }
      }
    }

    if (res.snapshot) {
      this.lastSnapshot = res.snapshot;
    }
    return {
      ok: res.ok,
      summary: res.summary,
      errorCode: res.errorCode,
    };
  }

  private async listTabsSummary(blockedDomains: string[]): Promise<TabInfoSummary[]> {
    const raw = await chrome.tabs.query({ lastFocusedWindow: true });
    return raw
      .filter((t): t is chrome.tabs.Tab & { id: number } => typeof t.id === 'number')
      .filter((t) => !(t.url ?? '').startsWith('chrome-extension://'))
      .slice(0, 20)
      .map((t) => {
        const url = t.url ?? '';
        const access = checkUrlAccess(url, blockedDomains);
        return {
          id: t.id,
          title: truncateText(t.title || '(Untitled)', 80),
          url: truncateText(url, 160),
          active: Boolean(t.active),
          restricted: !access.allowed,
        };
      });
  }

  private async ensureContentScript(tabId: number): Promise<boolean> {
    try {
      const ping = await chrome.tabs.sendMessage(tabId, { type: 'PING' } as BackgroundToContentMessage);
      if (ping && ping.ok) return true;
    } catch {
      // Not injected yet — inject idempotently below
    }

    try {
      await chrome.scripting.executeScript({
        target: { tabId },
        files: ['content.js'],
      });
      const pingAfter = await chrome.tabs.sendMessage(tabId, { type: 'PING' } as BackgroundToContentMessage);
      return Boolean(pingAfter && pingAfter.ok);
    } catch {
      return false;
    }
  }

  private async captureTabSnapshot(tabId: number): Promise<{ ok: boolean; snapshot?: PageSnapshot }> {
    const ready = await this.ensureContentScript(tabId);
    if (!ready) return { ok: false };
    try {
      const res = await this.sendToContentWithTimeout(tabId, { type: 'CAPTURE_SNAPSHOT' });
      return { ok: Boolean(res.ok && res.snapshot), snapshot: res.snapshot };
    } catch {
      return { ok: false };
    }
  }

  private async tryHighlightElement(tabId: number, targetId: string, stepNumber: number, label: string): Promise<void> {
    try {
      await chrome.tabs.sendMessage(tabId, {
        type: 'HIGHLIGHT_ELEMENT',
        targetId,
        stepNumber,
        label,
      } as BackgroundToContentMessage);
    } catch {
      // ignore if tab navigated or closed
    }
  }

  private async tryClearHighlight(tabId: number): Promise<void> {
    try {
      await chrome.tabs.sendMessage(tabId, { type: 'CLEAR_HIGHLIGHT' } as BackgroundToContentMessage);
    } catch {
      // ignore
    }
  }

  private async sendToContentWithTimeout(
    tabId: number,
    message: BackgroundToContentMessage
  ): Promise<ContentActionResult> {
    return new Promise((resolve) => {
      let settled = false;
      const timer = setTimeout(() => {
        if (!settled) {
          settled = true;
          resolve({
            ok: false,
            errorCode: 'ACTION_FAILED',
            summary: `Content action timed out after ${Math.round(STEP_TIMEOUT_MS / 1000)}s.`,
          });
        }
      }, STEP_TIMEOUT_MS);

      chrome.tabs
        .sendMessage(tabId, message)
        .then((res: ContentActionResult | undefined) => {
          if (settled) return;
          settled = true;
          clearTimeout(timer);
          if (res && typeof res === 'object' && typeof res.ok === 'boolean') {
            resolve(res);
          } else {
            resolve({
              ok: false,
              errorCode: 'ACTION_FAILED',
              summary: 'Content script returned an empty response (page may have navigated).',
            });
          }
        })
        .catch((err) => {
          if (settled) return;
          settled = true;
          clearTimeout(timer);
          resolve({
            ok: false,
            errorCode: 'ACTION_FAILED',
            summary: err instanceof Error ? err.message : 'Failed to communicate with content script.',
          });
        });
    });
  }

  private async waitForTabComplete(tabId: number, timeoutMs = NAV_WAIT_MS): Promise<void> {
    try {
      const current = await chrome.tabs.get(tabId);
      if (current.status === 'complete') {
        await new Promise((r) => setTimeout(r, 150));
        return;
      }
    } catch {
      return;
    }

    await new Promise<void>((resolve) => {
      let done = false;
      const finish = () => {
        if (done) return;
        done = true;
        chrome.tabs.onUpdated.removeListener(onUpdated);
        clearTimeout(timer);
        setTimeout(resolve, 150);
      };
      const onUpdated = (updatedId: number, info: chrome.tabs.TabChangeInfo) => {
        if (updatedId === tabId && info.status === 'complete') {
          finish();
        }
      };
      const timer = setTimeout(finish, timeoutMs);
      chrome.tabs.onUpdated.addListener(onUpdated);
    });
  }

  getLastSnapshot(): PageSnapshot | null {
    return this.lastSnapshot;
  }

  private isStateBusy(): boolean {
    return (
      this.state.status === 'planning' ||
      this.state.status === 'running' ||
      this.state.status === 'awaiting_approval'
    );
  }

  private hasActiveReservationOrState(): boolean {
    return (
      this.startReservationEpoch !== null ||
      this.approvalReservationEpoch !== null ||
      this.activeLoopEpoch !== null ||
      this.isStateBusy()
    );
  }
}
