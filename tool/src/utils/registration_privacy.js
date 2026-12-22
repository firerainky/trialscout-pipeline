const PRIVATE_KEY_PATTERN =
  /(contact|e-?mail|phone|telephone|mobile|fax|address)/i;

const sanitizeValue = (value) => {
  if (Array.isArray(value)) {
    return value.map(sanitizeValue);
  }
  if (!value || typeof value !== "object") {
    return value;
  }

  return Object.fromEntries(
    Object.entries(value)
      .filter(([key]) => !PRIVATE_KEY_PATTERN.test(key))
      .map(([key, nestedValue]) => [key, sanitizeValue(nestedValue)])
  );
};

/**
 * Remove registry contact details before registration data is sent to an LLM.
 * Investigator names and organizations are retained because they are useful
 * publication-search signals.
 */
export const sanitizeRegistrationForLlm = (registration) =>
  sanitizeValue(registration);
