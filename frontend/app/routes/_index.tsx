import type { LoaderFunctionArgs } from "react-router";
import { redirect } from "react-router";

export async function loader({ request }: LoaderFunctionArgs) {
  const url = new URL(request.url);

  // Embedded app request — redirect into the app frame
  if (url.searchParams.has("embedded")) {
    return redirect(`/app?${url.searchParams.toString()}`);
  }

  // Shop parameter — redirect into the app
  const shop = url.searchParams.get("shop");
  if (shop) {
    return redirect(`/app?shop=${shop}`);
  }

  // No context — redirect to app (App Bridge handles auth)
  return redirect("/app");
}

export default function Index() {
  return null;
}
