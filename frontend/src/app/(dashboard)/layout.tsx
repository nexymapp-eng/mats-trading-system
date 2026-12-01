import { cookies } from 'next/headers';
import { redirect } from 'next/navigation';
import { SESSION_COOKIE, isSessionTokenValid } from '@/lib/auth';

/**
 * Gate for all dashboard pages (server-side, Node runtime — reads runtime
 * env vars correctly, unlike Edge middleware).
 */
export default async function DashboardLayout({
  children,
}: Readonly<{ children: React.ReactNode }>) {
  const cookieStore = await cookies();
  const sessionToken = cookieStore.get(SESSION_COOKIE)?.value;
  const authenticated = await isSessionTokenValid(sessionToken);

  if (!authenticated) {
    redirect('/login');
  }

  return <>{children}</>;
}
