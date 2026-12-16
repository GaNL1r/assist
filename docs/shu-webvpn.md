# 上海大学教务直连接入

校内网可直连。校外先连接学校 aTrust VPN，再回 Assist 设置点「同步课表和考试」或「只同步考试」。学校入口为 <https://atrust.shu.edu.cn/>。网络不可达时仍可查看已有缓存，或导入 UTF-8 JSON、CSV 课表。

## 连接与会话

- Assist 的网络请求只发往 `jwxt.shu.edu.cn` 和 `newsso.shu.edu.cn`，两站始终校验 HTTPS 证书。教务站有时把同主机跳转写成 HTTP，例如根页返回 `301` 指向 `/sso/shulogin`。客户端在发送请求前将这类跳转升级到 HTTPS。
- 先用教务 `JSESSIONID` 查询。若教务要求登录，`/sso/shulogin` 会返回 `302` 到统一认证的 `/oauth/authorize`。有效的 `SHU_OAUTH2` 可让统一认证签发一次性回调，教务处理该回调后建立新会话。
- 统一认证要求重新登录时，用户可输入账密并按学校要求选择企业微信或短信验证码。验证码需要手动发送。勾选保留会话后，Assist 在统一认证成功时先加密保存 Cookie，教务回调完成后再保存教务会话。`shu_session.json` 继续使用 Windows 当前用户 DPAPI，旧文件里的 `SHU_OAUTH2` 可直接读取。旧版网关 Cookie 会被忽略。

## 课表与考试查询

- 课表页为 `/jwglxt/kbcx/xskbcx_cxXskbcxIndex.html?gnmkdm=N2151&layout=default`。只读查询提交 `xnm`、`xqm` 和 `kzlx=ck` 到 `/jwglxt/kbcx/xskbcx_cxXsgrkb.html?gnmkdm=N2151`，读取 `kbList`。教务可能返回有效的空列表，原有课表保留。
- 考试页为 `/jwglxt/kwgl/kscx_cxXsksxxIndex.html?gnmkdm=N358105&layout=default`。只读查询给同一路径加上 `doType=query`，提交 `xnm`、`xqm` 以及 `queryModel.currentPage` 和 `queryModel.showCount` 等分页参数。响应以 `items` 返回记录，以 `totalCount`、`totalPage`、`currentPage`、`showCount` 描述分页。空结果可返回 `totalPage=0`。已观察到 `kssj` 格式为 `YYYY-MM-DD(HH:MM-HH:MM)`。
- 学年与学期留空时，两项各用对应页面预选的 `xnm`、`xqm`。考试页若预选「全部」，则回退到课表页提供的默认学期。手动指定时，两项统一使用填写的学年与学期。
- 桌面和 CLI 只在用户发起后同步。课表预览需要核对校历后手动确认保存。考试按查询学期写入独立缓存，并与学习通考试合并展示。同步失败时保留对应缓存。
