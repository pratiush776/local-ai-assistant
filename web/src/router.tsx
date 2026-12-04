import { createBrowserRouter, Navigate } from 'react-router'
import { Shell } from './components/Shell'
import { Conversation } from './routes/Conversation'
import { NewChat } from './routes/NewChat'

export const router = createBrowserRouter([
  {
    element: <Shell />,
    children: [
      { index: true, element: <NewChat /> },
      { path: 'c/:threadId', element: <Conversation /> },
      // An unknown address goes back to a new chat.
      { path: '*', element: <Navigate to="/" replace /> },
    ],
  },
])
