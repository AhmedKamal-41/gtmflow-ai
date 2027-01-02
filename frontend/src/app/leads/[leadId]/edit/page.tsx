"use client";

import { useParams } from "next/navigation";
import { LeadEditor } from "@/components/LeadEditor";

export default function EditLeadPage() {
  const { leadId } = useParams<{ leadId: string }>();
  return <LeadEditor key={leadId} id={leadId} />;
}
