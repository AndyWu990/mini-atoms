import type { RuntimeErrorItem } from "./api";

// Keep in sync with ALLOWED_DEPENDENCIES on the backend (the Checker rejects anything else).
export const SANDBOX_DEPENDENCIES: Record<string, string> = {
  react: "^18.3.1",
  "react-dom": "^18.3.1",
  "lucide-react": "^0.460.0",
  recharts: "^2.13.3",
  "date-fns": "^4.1.0",
};

// Tailwind runs via the Play CDN inside the sandbox, so generated apps need no build config.
export const SANDBOX_EXTERNAL_RESOURCES = ["https://cdn.tailwindcss.com"];

/** Sandpack "show-error" action payload -> API shape. */
export function toRuntimeError(msg: {
  title?: string;
  message?: string;
  path?: string;
  line?: number;
  column?: number;
}): RuntimeErrorItem {
  const text = [msg.title, msg.message].filter(Boolean).join(": ") || "Unknown error";
  return { message: text.slice(0, 1800), file: msg.path, line: msg.line, column: msg.column };
}
