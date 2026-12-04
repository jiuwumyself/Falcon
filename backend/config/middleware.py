from django.middleware.gzip import GZipMiddleware


class NonStreamingGZipMiddleware(GZipMiddleware):
    """只压缩普通响应，流式响应原样放行。

    Django 的 compress_sequence 不会按事件 flush，SSE（AI 分析流式输出）会被
    gzip 缓冲住直到攒够数据才吐，前端看起来像卡死；文件下载流也没必要再压。
    """

    def process_response(self, request, response):
        if response.streaming:
            return response
        return super().process_response(request, response)
