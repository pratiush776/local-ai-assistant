import { createBrowserRouter, Navigate } from 'react-router'
import { Shell } from './components/Shell'
import { Conversation } from './routes/Conversation'
import { Home } from './routes/Home'

export const router = createBrowserRouter([
  {
    element: <Shell />,
    children: [
      { path: 'today', element: <Home /> },
      { path: 'history/:period', element: <Home /> },
      { path: 'c/:threadId', element: <Conversation /> },
      { path: '*', element: <Navigate to="/today" replace /> },
    ],
  },
])
