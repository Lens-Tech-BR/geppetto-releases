import { useEffect, useState, useSyncExternalStore } from 'react'
import { getZoomToast, subscribeZoomToast } from '../zoom'

const SHOW_MS = 1200

/** Aviso discreto com a porcentagem de zoom, some sozinho depois de ~1,2 s. */
export function ZoomToast() {
  const toast = useSyncExternalStore(subscribeZoomToast, getZoomToast)
  const [hiddenSeq, setHiddenSeq] = useState(0)
  useEffect(() => {
    if (!toast) return
    const t = window.setTimeout(() => setHiddenSeq(toast.seq), SHOW_MS)
    return () => window.clearTimeout(t)
  }, [toast])
  if (!toast || hiddenSeq === toast.seq) return null
  return (
    <div className="zoom-toast" role="status" aria-live="polite" key={toast.seq}>
      {toast.percent}%
    </div>
  )
}
