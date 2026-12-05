import { INVESTMENT_DISCLAIMER } from '../../utils/disclaimer';

/** Persistent footer shown on every dashboard route. */
export default function DisclaimerFooter() {
  return (
    <footer className="border-t border-slate-300 px-4 py-4 text-xs leading-5 text-slate-600 sm:px-6 dark:border-[#223248] dark:text-slate-400">
      <p>
        <span className="font-semibold">Not investment advice.</span> {INVESTMENT_DISCLAIMER}
      </p>
    </footer>
  );
}
