import { GatewayTransportError } from '@hermes/shared'

import { canonicalProfile, canonicalSessionKey } from './canonical-protocol'

/**
 * Marks the `session.interrupt` params of a person's Stop (the chat's and a tile's `cancelRun`). Only
 * those are bound to the clicked run and buffered across a reconnect: a delete, a rewind's
 * interrupt-first, `/stop` or a bot round keeps the send-time fence and is never replayed. A symbol key
 * never reaches the wire (JSON ignores it) yet survives the routing layers' `{ ...params }` spreads.
 */
export const USER_STOP: unique symbol = Symbol('hermes.userStop')

/**
 * A Stop bound to the exact execution that was running when the user clicked Stop.
 *
 * Kept only in memory while the client stays open: never persisted to disk, never replayed onto a
 * newer execution generation or an already-finished run, and never used for approvals or clarify answers.
 */
export interface BoundPendingStop {
  sessionId: string
  profile: string
  wireProfile?: string
  executionGeneration: number
  holdQueue: boolean
  // The buffer's era at bind time: a Stop rejected by the client's own close() stays unbuffered.
  era: number
}

/** The fence fields of an attach snapshot (`session.resume` / `create` / `activate`). */
export interface AttachSnapshotFence {
  execution_generation?: unknown
  running?: unknown
}

export function isTransientStopFailure(error: unknown): boolean {
  if (error instanceof GatewayTransportError) {
    return true
  }

  const reason = (error as { data?: { reason?: unknown } } | null | undefined)?.data?.reason

  return reason === 'runtime_draining'
}

export class PendingStopBuffer {
  private readonly pending = new Map<string, BoundPendingStop>()
  private readonly inFlight = new Set<string>()
  private currentEra = 0

  get era(): number {
    return this.currentEra
  }

  remember(stop: BoundPendingStop): void {
    if (stop.era !== this.currentEra) {
      return
    }

    this.pending.set(canonicalSessionKey(stop.sessionId, stop.profile), {
      ...stop,
      profile: canonicalProfile(stop.profile)
    })
  }

  forget(sessionId: string, profile?: unknown): void {
    const key = canonicalSessionKey(sessionId, profile)

    this.pending.delete(key)
    this.inFlight.delete(key)
  }

  /**
   * Reconcile a newly attached snapshot against any buffered Stop for `(profile, sessionId)`.
   *
   * Returns the bound Stop to send ONLY when the snapshot proves the exact same execution generation
   * is still running (and no delivery is already in flight for it). Any other snapshot (a different
   * generation or a non-running session) discards the Stop so it can never hit a later turn.
   */
  claimForSnapshot(sessionId: string, profile: unknown, snapshot: AttachSnapshotFence): BoundPendingStop | null {
    const key = canonicalSessionKey(sessionId, profile)
    const entry = this.pending.get(key)

    if (!entry) {
      return null
    }

    if (snapshot.execution_generation !== entry.executionGeneration || snapshot.running !== true) {
      this.pending.delete(key)
      this.inFlight.delete(key)

      return null
    }

    if (this.inFlight.has(key)) {
      return null
    }

    this.inFlight.add(key)

    return entry
  }

  finishDelivery(stop: BoundPendingStop, acceptedOrTerminal: boolean): void {
    const key = canonicalSessionKey(stop.sessionId, stop.profile)

    this.inFlight.delete(key)

    if (acceptedOrTerminal && this.pending.get(key)?.executionGeneration === stop.executionGeneration) {
      this.pending.delete(key)
    }
  }

  has(sessionId: string, profile?: unknown): boolean {
    return this.pending.has(canonicalSessionKey(sessionId, profile))
  }

  clear(): void {
    this.currentEra += 1
    this.pending.clear()
    this.inFlight.clear()
  }
}
