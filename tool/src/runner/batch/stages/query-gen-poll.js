import { STAGES } from "../utils/constants.js";
import { saveProgress } from "../utils/progress.js";

export async function stageQueryGenPoll({ options, progress }) {
  console.log("\n[QUERY_GEN_POLL] LLM requests run locally; no polling needed.");
  progress.stage = STAGES.QUERY_GEN_PROCESS;
  saveProgress(options.progressFile, progress);
}
