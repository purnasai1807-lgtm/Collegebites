import { proxyToBackend } from "../_proxy.js";

export function onRequest(context) {
  return proxyToBackend(context);
}
