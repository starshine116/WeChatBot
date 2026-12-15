# 许可证合规说明 / License Compliance Guide

## 项目许可证 / Project License

WeChatBot_WXAUTO_SE 遵循 **GNU GPL-3.0 或更高版本** 许可证（见 `LICENSE`）。

## 开源依赖 / Open-source Dependencies

`requirements.txt` 与 `libs/` 中保留的依赖均为开源组件（如 Flask、Requests、BeautifulSoup4、Pillow、pywin32 等），遵循各自的开源许可证。详见 `DEPENDENCIES.txt`。

## 微信自动化库（私有库，不在发布包内）/ Private WeChat Automation Libraries

以下库为第三方私有软件，其版权与授权归各自作者所有，**本发布包不附带其 wheel 或二进制文件**：

1. **wxautox4**（公开可下载的私有许可证包）
   - 由用户本机通过 `Run.bat` 从 PyPI 在线安装，或自行执行 `pip install wxautox4`。
   - 是否需要购买授权/激活、可用于何种用途，均以其作者及官方文档为准。

2. **wxautox4_wechatbot**（定制私有库，可选）
   - 仅在用户已自行取得授权并安装到本机时，程序会优先使用它。
   - 本发布包不再包含、也不再尝试从仓库内 `libs/` 安装该定制库。

## 说明 / Notes

- 本项目 GPL-3.0 许可适用于本项目原创及修改的源代码，不改变任何私有库的许可条款。
- 用户在安装或使用私有库前应自行确认获得相应授权，并遵守其许可限制。
- 私有库的获取方式、许可证与激活说明可能随作者调整，以作者官方渠道为准。
