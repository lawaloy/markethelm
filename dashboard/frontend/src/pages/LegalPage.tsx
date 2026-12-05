import React, { useEffect, useState } from 'react';
import { Link } from 'react-router';
import { legalApi } from '../services/api';
import type { LegalDocument, LegalDocumentKind } from '../types';

interface LegalPageProps {
  kind: LegalDocumentKind;
}

/** Renders `**Lead-in.** rest` as bold lead-in text; everything else stays plain text. */
function LegalText({ text }: { text: string }) {
  const match = /^\*\*(.+?)\*\*\s*(.*)$/.exec(text);
  if (!match) return <>{text}</>;
  return (
    <>
      <strong className="font-semibold text-slate-900 dark:text-slate-100">{match[1]}</strong>{' '}
      {match[2]}
    </>
  );
}

/** Terms of Service / Privacy Policy, served from /api/legal so operator settings apply. */
const LegalPage: React.FC<LegalPageProps> = ({ kind }) => {
  const [document, setDocument] = useState<LegalDocument | null>(null);
  const [error, setError] = useState(false);

  useEffect(() => {
    let active = true;
    setDocument(null);
    setError(false);
    legalApi
      .getDocument(kind)
      .then(({ data }) => {
        if (active) setDocument(data);
      })
      .catch(() => {
        if (active) setError(true);
      });
    return () => {
      active = false;
    };
  }, [kind]);

  const other =
    kind === 'terms'
      ? { to: '/privacy', label: 'Privacy Policy' }
      : { to: '/terms', label: 'Terms of Service' };

  return (
    <main className="mx-auto max-w-3xl px-4 py-10 sm:px-6" aria-labelledby="legal-title">
      {error && (
        <p
          role="alert"
          className="rounded-lg border border-red-500/30 bg-red-500/10 px-4 py-3 text-sm text-red-700 dark:text-red-300"
        >
          This document could not be loaded. Please try again later.
        </p>
      )}
      {!document && !error && (
        <div className="h-8 w-64 animate-pulse rounded-lg bg-slate-200 dark:bg-slate-700" />
      )}
      {document && (
        <article className="rounded-xl border border-slate-300 bg-[#f3f6f9] p-6 text-sm leading-6 text-slate-700 sm:p-8 dark:border-[#223248] dark:bg-[#0e1b2a] dark:text-slate-300">
          {document.draft && (
            <p
              role="note"
              className="mb-6 rounded-lg border border-amber-400/40 bg-amber-400/10 px-4 py-3 text-xs font-semibold text-amber-800 dark:text-amber-300"
            >
              Draft pending legal review. This document has not been reviewed by a lawyer and may
              change before launch.
            </p>
          )}
          <h1
            id="legal-title"
            className="text-2xl font-extrabold tracking-tight text-slate-950 dark:text-white"
          >
            {document.title}
          </h1>
          <p className="mt-1 text-xs text-slate-500 dark:text-slate-400">
            Version {document.version}
          </p>
          {document.blocks.map((block, index) => {
            if (block.type === 'heading') {
              return (
                <h2
                  key={index}
                  className="mt-6 text-base font-bold text-slate-900 dark:text-slate-100"
                >
                  {block.text}
                </h2>
              );
            }
            if (block.type === 'list') {
              return (
                <ul key={index} className="mt-3 list-disc space-y-1 pl-5">
                  {block.items.map((item, itemIndex) => (
                    <li key={itemIndex}>
                      <LegalText text={item} />
                    </li>
                  ))}
                </ul>
              );
            }
            return (
              <p key={index} className="mt-3">
                <LegalText text={block.text} />
              </p>
            );
          })}
          <p className="mt-8 text-xs">
            See also the{' '}
            <Link
              to={other.to}
              className="font-semibold text-teal-700 hover:underline dark:text-teal-300"
            >
              {other.label}
            </Link>
            .
          </p>
        </article>
      )}
    </main>
  );
};

export default LegalPage;
