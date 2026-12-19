import { Link } from 'react-router-dom';

export function NotFound() {
  return (
    <div className="sk-center">
      <h2>Not found</h2>
      <div>There is no page at this address.</div>
      <Link to="/">Go home</Link>
    </div>
  );
}
