import { Suspense, lazy } from "react";
import { Route, Routes } from "react-router-dom";
import Home from "./pages/Home";

// Sandpack is large: only load it when a workspace is opened.
const Workspace = lazy(() => import("./pages/Workspace"));
const PublicPage = lazy(() => import("./pages/PublicPage"));

export default function App() {
  return (
    <Suspense fallback={<div className="p-8 text-slate-400">Loading…</div>}>
      <Routes>
        <Route path="/" element={<Home />} />
        <Route path="/projects/:id" element={<Workspace />} />
        <Route path="/p/:slug" element={<PublicPage />} />
        <Route path="*" element={<Home />} />
      </Routes>
    </Suspense>
  );
}
