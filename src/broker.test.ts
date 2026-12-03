import { describe, expect, it } from 'vitest'
import { createBrokerClientOrderId } from './api'

describe('broker client order IDs', () => {
  it('stays within the shared 31-character MT5/cTrader contract', () => {
    const id = createBrokerClientOrderId()
    expect(id).toMatch(/^[A-Za-z0-9_-]{8,31}$/)
    expect(id).toHaveLength(27)
  })

  it('generates distinct idempotency keys', () => {
    expect(new Set(Array.from({ length: 50 }, createBrokerClientOrderId)).size).toBe(50)
  })
})
