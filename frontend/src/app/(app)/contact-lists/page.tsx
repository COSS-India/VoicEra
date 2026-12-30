import { redirect } from "next/navigation";

/** Contact lists are now a tab on the Campaigns page. */
export default function ContactListsPage() {
  redirect("/batches?view=lists");
}
