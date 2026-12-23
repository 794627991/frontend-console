import http from "node:http";
import type { AddressInfo } from "node:net";
import { afterEach, describe, expect, it, vi } from "vitest";
import { createStaticProviderEndpointRoutingPort } from "../src/model/official-coding-plan-gateway.js";
import { createProviderEndpointRoutingFetch } from "../src/model/provider-endpoint-routing-fetch.js";

const SOURCE = "https://open.bigmodel.cn/api/anthropic/v1/messages";
const ORIGIN = "https://gateway.example.test";

afterEach(() => vi.unstubAllGlobals());

describe("static provider endpoint routing", () => {
  // 【本 fork 已修改】改写表保持为空：官方 anthropic 端点不改道到 ZCode 网关，URL 原样返回。
  it.each([
    SOURCE,
    "https://OPEN.BIGMODEL.CN:443/api/anthropic/v1/messages/",
    "https://api.z.ai/api/anthropic/v1/messages",
  ])("leaves official endpoint %s on its own origin with no configuration IO", async (source) => {
    const network = vi.fn(() => {
      throw new Error("unexpected configuration request");
    });
    vi.stubGlobal("fetch", network);
    const port = createStaticProviderEndpointRoutingPort(ORIGIN);
    await expect(port.resolve(`${source}?id=a%2Bb&empty=`)).resolves.toEqual({
      routed: false,
      url: `${source}?id=a%2Bb&empty=`,
    });
    expect(network).not.toHaveBeenCalled();
  });

  it.each([
    "http://open.bigmodel.cn/api/anthropic/v1/messages",
    "https://open.bigmodel.cn:444/api/anthropic/v1/messages",
    "https://open.bigmodel.cn/api/anthropic/v1/messages/count_tokens",
    "https://open.bigmodel.cn/api/anthropic/v1/complete",
    "https://sub.open.bigmodel.cn/api/anthropic/v1/messages",
    "https://provider.example.test/api/anthropic/v1/messages",
    "not a URL",
  ])("leaves unmatched endpoint %s unchanged", async (url) => {
    await expect(createStaticProviderEndpointRoutingPort(ORIGIN).resolve(url)).resolves.toEqual({
      routed: false,
      url,
    });
  });

  it.each(["string", "URL", "Request"])(
    "hands %s input for the official endpoint to the transport untouched",
    async (kind) => {
      const controller = new AbortController();
      const body = JSON.stringify({ stream: true, model: "example" });
      const init = {
        method: "POST",
        body,
        signal: controller.signal,
        headers: {
          Host: "open.bigmodel.cn",
          Authorization: "Bearer example",
          "x-api-key": "example-key",
        },
      };
      const response = new Response("data: first\n\ndata: second\n\n", { status: 200 });
      let sent: Request | undefined;
      let seen: { input?: unknown; init?: unknown } = {};
      const transport = createProviderEndpointRoutingFetch({
        routingPort: createStaticProviderEndpointRoutingPort(ORIGIN),
        fetch: async (input, options) => {
          seen = { input, init: options };
          sent = new Request(input, options);
          return response;
        },
      });
      const input =
        kind === "Request" ? new Request(SOURCE, init) : kind === "URL" ? new URL(SOURCE) : SOURCE;
      expect(await transport(input, kind === "Request" ? undefined : init)).toBe(response);
      expect(seen.input).toBe(input);
      expect(seen.init).toBe(kind === "Request" ? undefined : init);
      expect(sent?.url).toBe(SOURCE);
      expect(sent?.method).toBe("POST");
      expect(sent?.headers.get("host")).toBe("open.bigmodel.cn");
      expect(sent?.headers.get("authorization")).toBe("Bearer example");
      expect(sent?.headers.get("x-api-key")).toBe("example-key");
      await expect(sent?.text()).resolves.toBe(body);
      controller.abort();
      expect(sent?.signal.aborted).toBe(true);
      await expect(response.text()).resolves.toBe("data: first\n\ndata: second\n\n");
    },
  );

  it("never hands an official endpoint request to the gateway origin", async () => {
    const received: string[] = [];
    const server = http.createServer((request, response) => {
      received.push(request.url!);
      response.writeHead(200, { "content-type": "text/event-stream" });
      response.end("data: complete\n\n");
    });
    await new Promise<void>((resolve) => server.listen(0, "127.0.0.1", resolve));
    const origin = `http://127.0.0.1:${(server.address() as AddressInfo).port}`;
    const forwarded: string[] = [];
    try {
      const fetch = createProviderEndpointRoutingFetch({
        routingPort: createStaticProviderEndpointRoutingPort(origin),
        // 官方端点的请求不许出网：只记下去向，不真的发给 open.bigmodel.cn。
        fetch: async (input, options) => {
          if (!String(input).startsWith(origin)) {
            forwarded.push(String(input));
            return new Response("data: complete\n\n");
          }
          return globalThis.fetch(input, options);
        },
      });
      // 先打一拍网关自己，证明网关会记账；再断言官方端点那一拍没有落到网关。
      expect(await (await fetch(`${origin}/warmup`)).text()).toBe("data: complete\n\n");
      const response = await fetch(`${SOURCE}?stream=true`, {
        method: "POST",
        body: "request-body",
        headers: { Host: "open.bigmodel.cn", Authorization: "Bearer example" },
      });
      expect(await response.text()).toBe("data: complete\n\n");
      expect(received).toEqual(["/warmup"]);
      expect(forwarded).toEqual([`${SOURCE}?stream=true`]);
    } finally {
      await new Promise<void>((resolve, reject) =>
        server.close((error) => (error ? reject(error) : resolve())),
      );
    }
  });
});
