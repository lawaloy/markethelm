import { Link } from 'react-router';
import { INVESTMENT_DISCLAIMER } from '../../utils/disclaimer';

const linkClass =
  'font-semibold text-slate-700 underline-offset-2 hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-teal-500 dark:text-slate-300';

/** Persistent footer shown on every dashboard route. */
export default function DisclaimerFooter() {
  return (
    <footer className="border-t border-slate-300 px-4 py-4 text-xs leading-5 text-slate-600 sm:px-6 dark:border-[#223248] dark:text-slate-400">
      <p>
        <span className="font-semibold">Not investment advice.</span> {INVESTMENT_DISCLAIMER}
      </p>
      <nav aria-label="Legal" className="mt-2 flex gap-4">
        <Link to="/terms" className={linkClass}>
          Terms of Service
        </Link>
        <Link to="/privacy" className={linkClass}>
          Privacy Policy
        </Link>
      </nav>
    </footer>
  );
}
