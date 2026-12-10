interface ProblemProps {
  message: string;
  retry: () => unknown;
  action?: string;
}

export function Problem({ message, retry, action = "Try again" }: ProblemProps) {
  return (
    <div className="panel problem" role="alert">
      <p>{message}</p>
      <button type="button" onClick={() => void retry()}>
        {action}
      </button>
    </div>
  );
}
