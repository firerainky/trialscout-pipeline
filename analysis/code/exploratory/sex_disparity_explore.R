suppressMessages({library(dplyr); library(data.table); library(lubridate)})
setwd("/Users/love.ahnstrom/Documents/TrialScout/trialscout/analysis")

load("./data/finalSamplePatched.rda")
tool_results <- read.csv("./data/results-final-run.csv") %>% select(nct_id, starts_with("tool"))
merged_trials <- left_join(x = tool_results, y = df, by = join_by(nct_id == `NCT Number`)) %>%
  mutate(tool_results = !is.na(tool_results) & tool_results == 1) %>%
  mutate(tool_or_summary = tool_results | (`Study Results` == "YES"),
         has_summary_results = `Study Results` == "YES")

early_phases_list <- c("EARLY_PHASE1", "PHASE1")

df_model <- merged_trials %>%
  filter(!is.na(Sex) & Sex != "",
         !is.na(lead_sponsor_type) & lead_sponsor_type != "",
         !is.na(Phases) & Phases != "") %>%
  mutate(
    Sex_Category = if_else(Sex == "MALE", "Male", "Other"),
    is_industry = if_else(lead_sponsor_type == "INDUSTRY", "Industry", "Non-industry"),
    Phase_Category = if_else(Phases %in% early_phases_list, "Early Phase", "Later Phase")
  ) %>%
  mutate(
    Sex_Category = factor(Sex_Category, levels = c("Other", "Male")),
    is_industry = factor(is_industry, levels = c("Non-industry", "Industry")),
    Phase_Category = factor(Phase_Category, levels = c("Later Phase", "Early Phase"))
  )

cat("N used (complete cases for Sex, Sponsor, Phase):", nrow(df_model), "\n")
cat("N male-only:", sum(df_model$Sex_Category == "Male"), "\n\n")

format_p <- function(p) ifelse(p < 0.001, "p<0.001", sprintf("p=%.3f", p))

report_model <- function(model, label) {
  cat("-----", label, "-----\n")
  co <- summary(model)$coefficients
  ci <- confint(model)
  for (term in rownames(co)) {
    if (term == "(Intercept)") next
    or_ <- exp(co[term, "Estimate"])
    ci_ <- exp(ci[term, ])
    cat(sprintf("  %-45s OR=%.3f (95%% CI %.3f-%.3f), %s\n",
                term, or_, ci_[1], ci_[2], format_p(co[term, "Pr(>|z|)"])))
  }
  cat("\n")
}

run_outcome <- function(outcome_var, outcome_label) {
  cat("=====================================================\n")
  cat("OUTCOME:", outcome_label, "(", outcome_var, ")\n")
  cat("=====================================================\n")
  form_main <- as.formula(paste(outcome_var, "~ Sex_Category + Phase_Category + is_industry"))
  form_i1   <- as.formula(paste(outcome_var, "~ Sex_Category * is_industry + Phase_Category"))
  form_i2   <- as.formula(paste(outcome_var, "~ Sex_Category * is_industry + Sex_Category * Phase_Category"))

  m_main     <- glm(form_main, data = df_model, family = binomial())
  m_interact <- glm(form_i1,   data = df_model, family = binomial())
  m_interact2<- glm(form_i2,   data = df_model, family = binomial())

  report_model(m_main,      "Model 1: main effects (sex + phase + sponsor)")
  report_model(m_interact,  "Model 2: + Sex x Industry interaction")
  report_model(m_interact2, "Model 3: + Sex x Phase interaction")

  cat("LRT, Model 1 vs Model 2 (Sex x Industry interaction):\n")
  print(anova(m_main, m_interact, test = "Chisq")[2, ])
  cat("LRT, Model 2 vs Model 3 (Sex x Phase interaction):\n")
  print(anova(m_interact, m_interact2, test = "Chisq")[2, ])
  cat("\n\n")
}

run_outcome("has_summary_results", "Summary results posted to registry")
run_outcome("tool_or_summary",     "Reported (summary OR published)")
run_outcome("tool_results",        "Published (journal article found by TrialScout)")
