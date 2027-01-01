import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import '../index.css'
import HistoryPreviewApp from './HistoryPreviewApp'

createRoot(document.getElementById('root')).render(
  <StrictMode>
    <HistoryPreviewApp />
  </StrictMode>,
)
