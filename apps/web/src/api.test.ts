import { describe, expect, it, vi } from 'vitest'
import { ApiError, api } from './api'

describe('api error handling', () => {
  it('turns a non-2xx error body into ApiError with code, message and status', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue({
      ok: false,
      status: 409,
      text: async () => JSON.stringify({ error: { code: 'conflict', message: 'x' } }),
    }))
    try {
      await api.getOverview()
      throw new Error('expected getOverview to throw')
    } catch (err) {
      expect(err).toBeInstanceOf(ApiError)
      const apiErr = err as ApiError
      expect(apiErr.code).toBe('conflict')
      expect(apiErr.message).toBe('x')
      expect(apiErr.status).toBe(409)
    } finally {
      vi.unstubAllGlobals()
    }
  })
})
