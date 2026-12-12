import React from "react";
import ReactDOM from "react-dom/client";
import App from "./App";
import "./index.css";
import { initPwaListeners } from "./utils/pwa";

initPwaListeners();

if (import.meta.env.PROD && "serviceWorker" in navigator) {
  window.addEventListener("load", () => {
    navigator.serviceWorker.register("/sw.js").then(async (registration) => {
      window.addEventListener("online", () => {
        if (!("SyncManager" in window)) return;
        void (registration as ServiceWorkerRegistration & {
          sync: { register(tag: string): Promise<void> };
        }).sync.register("collegebites-offline-sync").catch(() => {});
      });
    }).catch(() => {
      // Service worker registration is non-blocking; online browsing still works normally
    });
  });
}

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <App />
  </React.StrictMode>
);
