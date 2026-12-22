import { STAGES } from "../utils/constants.js";
import { saveProgress } from "../utils/progress.js";

export async function stageResultGenPoll({ options, progress }) {
  console.log("\n[RESULT_GEN_POLL] LLM requests run locally; no polling needed.");
  progress.stage = STAGES.RESULT_GEN_PROCESS;
  saveProgress(options.progressFile, progress);
}
