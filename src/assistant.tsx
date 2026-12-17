import { t } from "./i18n";
import { useEffect, useRef, useState } from "react";
import { RefreshCw, Sparkles, X } from "lucide-react";
import type { Action } from "./catalog";

type Question = { question: string; options: string[] };
type Proposal = { goal: string; criterion: string };
type Result = { questions: Question[] } | Proposal;
type Props = {
  draft: Action;
  close: () => void;
  apply: (changes: Partial<Proposal>) => void;
};

export function SuggestionDialog({ draft, close, apply }: Props) {
  const dialog = useRef<HTMLDialogElement>(null);
  const controller = useRef<AbortController | null>(null);
  const [questions, setQuestions] = useState<Question[]>([]);
  const [answers, setAnswers] = useState<string[]>([]);
  const [proposal, setProposal] = useState<Proposal>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  async function generate() {
    const abort = new AbortController();
    controller.current = abort;
    setBusy(true);
    setError("");
    try {
      const { site_id, name, goal, criterion } = draft;
      const response = await fetch("/api/actions/suggest", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        signal: abort.signal,
        body: JSON.stringify({
          site_id,
          name,
          goal,
          criterion,
          regenerate: !!proposal,
          answers: questions.map(({ question }, i) => ({
            question,
            answer: answers[i].trim(),
          })),
        }),
      });
      const data = await response.json();
      if (!response.ok) {
        setError(
          typeof data.detail === "string" && response.status !== 405
            ? data.detail
            : t("Verifica os campos e a versão do servidor."),
        );
        return;
      }
      const result: Result = data;
      if ("questions" in result) {
        setQuestions(result.questions);
        setAnswers(result.questions.map(() => ""));
      } else setProposal(result);
      dialog.current?.scrollTo(0, 0);
    } catch {
      if (!abort.signal.aborted)
        setError(t("Não foi possível contactar o servidor. Tenta novamente."));
    } finally {
      if (!abort.signal.aborted) setBusy(false);
    }
  }
  useEffect(() => {
    const el = dialog.current!;
    el.showModal();
    void generate();
    return () => {
      controller.current?.abort();
      el.close();
    };
  }, []);
  const dismiss = proposal ? t("Descartar") : t("Cancelar");
  return (
    <dialog
      className="suggestion"
      ref={dialog}
      aria-labelledby="suggest-title"
      onCancel={close}
    >
      <div className="suggest-heading">
        <h2 id="suggest-title">
          <Sparkles />
          {proposal
            ? t("Rever sugestões")
            : questions.length
              ? t("Vamos melhorar a tua ação")
              : t("Sugerir com IA")}
        </h2>
        <button
          type="button"
          aria-label={t("Fechar sugestões")}
          onClick={close}
        >
          <X />
        </button>
      </div>
      {busy && <p role="status">{t("A preparar sugestões…")}</p>}
      {error && <aside role="alert">{error}</aside>}
      {proposal ? (
        <>
          <p>
            {t(
              "Escolhe o que aplicar ao rascunho. Podes editar os textos antes de guardar.",
            )}{" "}
          </p>
          {(["goal", "criterion"] as const).map((key) => (
            <div className="suggest-block" key={key}>
              <h3>
                {key === "goal"
                  ? t("Instruções sugeridas")
                  : t("Critério de conclusão sugerido")}
              </h3>
              <p>{proposal[key]}</p>
              {draft[key] && (
                <details>
                  <summary>{t("Ver texto atual")}</summary>
                  <p>{draft[key]}</p>
                </details>
              )}
              <button
                type="button"
                className="outline"
                disabled={busy}
                onClick={() => apply({ [key]: proposal[key] })}
              >
                {key === "goal"
                  ? t("Aplicar instruções")
                  : t("Aplicar critério")}
              </button>
            </div>
          ))}
        </>
      ) : (
        questions.length > 0 && (
          <>
            <p className="hint">
              {t(
                "Escolhe uma opção ou escreve a tua resposta. As respostas serão enviadas à OpenAI. Não incluas dados pessoais ou credenciais.",
              )}{" "}
            </p>
            {questions.map(({ question, options }, i) => {
              const answer = (value: string) =>
                setAnswers((old) => old.map((a, j) => (j === i ? value : a)));
              return (
                <fieldset key={i} disabled={busy}>
                  <legend>{question}</legend>
                  {options.map((option) => (
                    <label key={option}>
                      <input
                        type="radio"
                        name={"answer-" + i}
                        checked={answers[i] === option}
                        onChange={() => answer(option)}
                      />
                      {option}
                    </label>
                  ))}
                  <input
                    aria-label={t("Resposta livre") + " " + (i + 1)}
                    placeholder={t("Ou escreve outra resposta…")}
                    maxLength={1000}
                    value={options.includes(answers[i]) ? "" : answers[i]}
                    onChange={(e) => answer(e.target.value)}
                  />
                </fieldset>
              );
            })}
          </>
        )
      )}
      <div className="suggest-buttons">
        <button type="button" onClick={close}>
          {dismiss}
        </button>
        {proposal && (
          <button
            type="button"
            className="outline"
            disabled={busy}
            onClick={generate}
          >
            <RefreshCw />
            {t("Gerar novamente")}{" "}
          </button>
        )}
        {proposal ? (
          <button
            type="button"
            className="primary"
            disabled={busy}
            onClick={() => apply(proposal)}
          >
            {t("Aplicar ambos")}{" "}
          </button>
        ) : (
          !busy && (
            <button
              type="button"
              className="primary"
              disabled={answers.some((a) => !a.trim())}
              onClick={generate}
            >
              {error ? t("Tentar novamente") : t("Gerar sugestões")}
            </button>
          )
        )}
      </div>
    </dialog>
  );
}
