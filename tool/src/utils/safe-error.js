// Request objects, messages and stacks can contain headers, query strings and bodies.
// Only expose fixed categories and numeric status codes at output boundaries.
const categories = new Set([
  "ECONNRESET", "ECONNREFUSED", "ETIMEDOUT", "ENOTFOUND", "EAI_AGAIN",
  "ERR_CANCELED", "ERR_NETWORK", "ENOENT", "EACCES", "ENOSPC",
]);

export function safeError(error) {
  const status = error?.response?.status ?? error?.status;
  const code = error?.code ?? error?.cause?.code;
  if (Number.isInteger(status) && status >= 400 && status <= 599) {
    return `HTTP ${status}`;
  }
  if (categories.has(code)) return code;
  if (error?.name === "TimeoutError") return "Request timed out";
  if (error instanceof SyntaxError) return "Invalid input format";
  return "Operation failed";
}
