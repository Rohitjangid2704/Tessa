import { useMutation, useQueryClient } from "@tanstack/react-query";
import { api } from "@/lib/api/client";
import { qk } from "@/lib/api/query-keys";
import { unwrap } from "@/lib/api/unwrap";

export function useStartDemo() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: () => unwrap(api.POST("/api/v1/demo")),
    onSuccess: (demo) => {
      queryClient.setQueryData(qk.demo(), demo);
      void queryClient.invalidateQueries({ queryKey: qk.targets.options() });
      void queryClient.invalidateQueries({ queryKey: qk.targets.lists() });
    },
  });
}
