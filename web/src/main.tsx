import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import App from "./App";
import { ErrorBoundary } from "./components/ErrorBoundary";
import "./styles.css";
import { registerSW } from "virtual:pwa-register";

// `registerType: "autoUpdate"` only controls the service worker BODY. Without this
// import vite-plugin-pwa emits a bare `navigator.serviceWorker.register` with no
// controllerchange listener, so a new build took two full page loads to appear.
registerSW({ immediate: true });

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <ErrorBoundary>
      <App />
    </ErrorBoundary>
  </StrictMode>,
);
