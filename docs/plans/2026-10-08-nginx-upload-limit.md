# Nginx上传大小限制修复

B黑盒报告：212KB通过、1.44MB返回Nginx HTML413。生产站点没有配置client_max_body_size，继承默认1MiB，而应用单文件允许10MiB、单批25MiB，限制不一致。

2026-10-08 20:19:53（北京时间）备份站点配置到/opt/yinzheng-backups/pre-nginx-upload-20261008T121953Z，server层增加client_max_body_size 32m，为附件之外的multipart表单字段及文件头留空间。nginx -t通过后热加载，未重启后端。应用10MiB/25MiB校验不变；配置已归档docker/nginx-yinzheng.conf。

实测使用包含已验证扫描图像的单页PDF，元数据加入填充使文件达到2342383字节，请求2342683字节。修改前公网HTML413；修改后200、9段ocr，读取完整材料中的“79.5万元”命中，测试匿名会话删除200。11MiB单文件以及3×9MiB批次均返回应用JSON413、code=upload_limit。没有调用付费模型。

首次测试脚本把上传返回的50字preview当完整text，文字断言失败；读取/materials/{id}并携会话口令后复测通过。未为通过测试修改原文、OCR或解析器。

脚本tests/evals/probe_nginx_upload_limit_20261008.py通过--sample指定含79.5万元的合法扫描样本、--phase before/after及--output输出报告。最终证据docs/releases/2026-10-08-nginx-upload-verification.json；部署/原失败报告在项目根后端审查/整改/release-20261008-eight-issues/，未入库测试会话口令或大文件原样本。

官网源码缺口此前已由冻结提交cd5b22d补齐；本次只增加反向代理配置和验证记录，不替换官网或模型后端。
