import { Check, CircleHelp, ShieldAlert, X } from "lucide-react";
import { useState } from "react";

import { answerParts, choices, details, questionOf, type ApprovalDecision, type Question } from "../lib/approval";
import type { PendingApproval } from "../lib/core";
import { t } from "../lib/i18n";

type Decide = (decision: ApprovalDecision, comment?: string) => void;

function QuestionCard({ question: { question, options, multiple }, busy, decide }: { question: Question; busy: boolean; decide: Decide }) {
  const [chosen, setChosen] = useState<string[]>([]);
  return <div className="chat-approval-card chat-question" role="group" aria-label={question}>
    <div className="chat-approval-head"><strong><CircleHelp aria-hidden="true"/> {question}</strong></div>
    <div className="chat-question-options">
      {options.map(option => {
        const [answer, why] = answerParts(option);
        return <button key={option} type="button" disabled={busy} aria-pressed={multiple ? chosen.includes(option) : undefined}
          onClick={() => multiple ? setChosen(current => current.includes(option) ? current.filter(item => item !== option) : [...current, option]) : decide("approved", option)}>
          <b>{answer}</b>{why && <small>{why}</small>}
        </button>;
      })}
    </div>
    <div className="chat-approval-actions">
      {multiple && <button type="button" className="approve-once" disabled={busy || !chosen.length}
        onClick={() => decide("approved", options.filter(option => chosen.includes(option)).join("; "))}><Check aria-hidden="true"/> {t("Confirm")}</button>}
      <button type="button" disabled={busy} onClick={() => decide("denied")}>{t("You decide")}</button>
      <small className="muted">{t("Or write another answer below.")}</small>
    </div>
  </div>;
}

/** What the agent waits for: a yes, or the answer to a question. */
export function ApprovalCard({ approval, busy, decide }: { approval: PendingApproval; busy: boolean; decide: Decide }) {
  const question = questionOf(approval);
  if (question) return <QuestionCard key={approval.id} question={question} busy={busy} decide={decide}/>;
  return <div className={`chat-approval-card risk-${approval.risk}`} role="alert">
    <div className="chat-approval-head">
      <strong><ShieldAlert aria-hidden="true"/> {t("Prism asks for your permission")}</strong>
      <span className={`risk-badge risk-${approval.risk}`}>{approval.tool}</span>
    </div>
    <p>{approval.reason}</p>
    {approval.preview_data_url && <div className="chat-approval-preview"><img src={approval.preview_data_url} alt={t("What Prism is about to click")}/></div>}
    <pre>{details(approval)}</pre>
    <div className="chat-approval-actions">
      {choices(approval).map(choice => <button key={choice.decision} type="button" className={choice.look === "deny" ? "deny" : `approve-${choice.look}`} disabled={busy}
        onClick={() => decide(choice.decision)}>
        {choice.look === "once" && <Check aria-hidden="true"/>}{choice.look === "deny" && <X aria-hidden="true"/>} {choice.label}
      </button>)}
    </div>
  </div>;
}
