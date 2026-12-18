import { GatewayTransportError } from '@hermes/shared'
import { describe, expect, test } from 'vitest'

import { isTransientStopFailure, PendingStopBuffer } from './pending-stops'

describe('PendingStopBuffer: a Stop bound to the run it was clicked on', () => {
  test('claims a buffered Stop only when reconnected to the exact same running generation and profile', () => {
    const buffer = new PendingStopBuffer()
    buffer.remember({ sessionId: 'sess-1', profile: 'alpha', wireProfile: 'alpha', executionGeneration: 7, holdQueue: true, era: buffer.era })

    // Different profile with same session ID and generation must never claim alpha's Stop.
    expect(buffer.claimForSnapshot('sess-1', 'beta', { execution_generation: 7, running: true })).toBeNull()
    expect(buffer.has('sess-1', 'alpha')).toBe(true)

    // Matching profile + session + generation + running claims once (single-flight).
    const claimed = buffer.claimForSnapshot('sess-1', 'alpha', { execution_generation: 7, running: true })
    expect(claimed).toEqual({
      sessionId: 'sess-1',
      profile: 'alpha',
      wireProfile: 'alpha',
      executionGeneration: 7,
      holdQueue: true,
      era: 0
    })
    expect(buffer.claimForSnapshot('sess-1', 'alpha', { execution_generation: 7, running: true })).toBeNull()

    // Another transient drop keeps the Stop buffered for the next reconnect.
    buffer.finishDelivery(claimed!, false)
    expect(buffer.has('sess-1', 'alpha')).toBe(true)
    const reclaimed = buffer.claimForSnapshot('sess-1', 'alpha', { execution_generation: 7, running: true })
    expect(reclaimed).toEqual(claimed)

    // Acceptance or confirmed refusal retires the Stop.
    buffer.finishDelivery(reclaimed!, true)
    expect(buffer.has('sess-1', 'alpha')).toBe(false)
  })

  test('discards a buffered Stop when reconnect shows a newer generation or non-running session', () => {
    const buffer = new PendingStopBuffer()
    buffer.remember({ sessionId: 'sess-1', profile: 'default', executionGeneration: 3, holdQueue: false, era: buffer.era })
    expect(buffer.claimForSnapshot('sess-1', 'default', { execution_generation: 4, running: true })).toBeNull()
    expect(buffer.has('sess-1', 'default')).toBe(false)

    buffer.remember({ sessionId: 'sess-2', profile: 'default', executionGeneration: 5, holdQueue: false, era: buffer.era })
    expect(buffer.claimForSnapshot('sess-2', 'default', { execution_generation: 5, running: false })).toBeNull()
    expect(buffer.has('sess-2', 'default')).toBe(false)
  })

  test('a Stop bound before clear() stays unbuffered when its failure arrives afterwards', () => {
    const buffer = new PendingStopBuffer()
    const bound = { sessionId: 'sess-1', profile: 'default', executionGeneration: 3, holdQueue: false, era: buffer.era }

    buffer.clear()
    buffer.remember(bound)

    expect(buffer.has('sess-1', 'default')).toBe(false)
  })

  test('classifies transport errors and runtime_draining as transient, and other refusals as terminal', () => {
    expect(isTransientStopFailure(new GatewayTransportError('no_reply', 'no reply'))).toBe(true)
    expect(isTransientStopFailure(new GatewayTransportError('connection_changed', 'reconnecting'))).toBe(true)
    expect(isTransientStopFailure({ data: { reason: 'runtime_draining' } })).toBe(true)
    expect(isTransientStopFailure({ data: { reason: 'stale_generation' } })).toBe(false)
    expect(isTransientStopFailure({ data: { reason: 'not_found' } })).toBe(false)
    expect(isTransientStopFailure(new Error('generic'))).toBe(false)
  })
})
