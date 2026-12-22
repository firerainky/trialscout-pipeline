// Backwards-compatible aliases for code importing the former provider module.
export {
  createLlmResponse as createDeepSeekResponse,
  createStructuredLlmResponse as createStructuredDeepSeekResponse,
  executeLlmRequests as executeDeepSeekRequests,
  extractResponseText,
  zodResponseFormat,
} from "./llm.js";
