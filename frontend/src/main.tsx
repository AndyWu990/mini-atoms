import ReactDOM from "react-dom/client";
import { BrowserRouter } from "react-router-dom";
import App from "./App";
import "./index.css";

// No <React.StrictMode>: in dev its double-invoked effects leave Sandpack's loading overlay
// stuck on top of the preview. Production builds are unaffected.
ReactDOM.createRoot(document.getElementById("root")!).render(
  <BrowserRouter>
    <App />
  </BrowserRouter>,
);
