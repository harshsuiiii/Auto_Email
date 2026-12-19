import { EmailView } from "./email-view";

export default async function EmailPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  return <EmailView key={id} id={id} />;
}
