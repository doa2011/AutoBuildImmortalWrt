'use strict';
'require view';
'require rpc';
'require ui';

const status = rpc.declare({
	object: 'softether4-admin',
	method: 'status',
	expect: { '': {} },
	reject: true
});

const changeService = rpc.declare({
	object: 'softether4-admin',
	method: 'service',
	params: [ 'action' ],
	expect: { '': {} },
	reject: true
});

const manage = rpc.declare({
	object: 'softether4-admin',
	method: 'manage',
	params: [ 'op', 'port', 'admin', 'hub', 'user', 'secret' ],
	expect: { '': {} },
	reject: true
});

const labels = {
	service_applied: '已更新服务状态。',
	service_queued: '服务命令已提交，正在等待结果…',
	service_busy: '已有服务命令正在执行。',
	service_incomplete: '暂未确认命令完成，请刷新后核对服务状态。',
	management_applied: '配置已提交到本机 SoftEther。新建用户还需单独设置用户密码。',
	management_read: '已读取。',
	invalid_request: '请求格式无效。',
	invalid_action: '不支持这项操作。',
	invalid_port: '请输入 1–65535 的现有本机 TCP 监听端口。',
	invalid_password: '密码格式无效。现有密码最多 63 个 ASCII 字符；新密码须为 12–48 个允许的字符。',
	invalid_name: '名称须为 1–31 个 ASCII 字母、数字、下划线、点或连字符，不能以点或连字符开头。',
	service_stopped: 'SoftEther 服务未运行。',
	service_failed: '操作未成功，请检查系统日志或端口冲突。',
	management_failed: '管理操作未成功，请检查监听端口、当前密码、名称和系统日志。',
	local_error: '本机无法建立临时工作区。'
};

return view.extend({
	load: function() {
		return status().catch(function() { return {}; });
	},

	render: function(initial) {
		const detail = E('p', { 'role': 'status' }, '');
		const notice = E('p', { 'role': 'status' }, '');
		const output = E('pre', { 'style': 'white-space:pre-wrap;overflow:auto;max-height:32em', 'hidden': '' });
		const port = E('input', { 'class': 'cbi-input-text', 'type': 'number', 'min': '1', 'max': '65535', 'value': '5555' });
		const admin = E('input', { 'class': 'cbi-input-password', 'type': 'password', 'maxlength': '63', 'autocomplete': 'off' });
		const hub = E('input', { 'class': 'cbi-input-text', 'type': 'text', 'maxlength': '31', 'value': 'DEFAULT' });
		const user = E('input', { 'class': 'cbi-input-text', 'type': 'text', 'maxlength': '31' });
		const secret = E('input', { 'class': 'cbi-input-password', 'type': 'password', 'maxlength': '48', 'autocomplete': 'new-password' });
		const buttons = [];
		let busy = false;

		function showStatus(result) {
			detail.textContent = result.busy === true ? _('服务命令执行中。') : result.installed === true
				? _('运行：%s；开机启动：%s。').format(result.running ? _('是') : _('否'), result.enabled ? _('是') : _('否'))
				: _('没有检测到 SoftEther 4 服务，或账号不具备读取权限。');
		}

		function showResult(result) {
			notice.textContent = labels[result.message] || _('未收到有效响应。');
			output.textContent = typeof result.output === 'string' ? result.output : '';
			output.hidden = !output.textContent;
		}

		function btn(title, work) {
			const button = E('button', {
				'class': 'cbi-button cbi-button-action',
				'type': 'button',
				'click': function(ev) {
					ev.preventDefault();
					if (busy)
						return;
					busy = true;
					buttons.forEach(function(b) { b.disabled = true; });
					notice.textContent = _('处理中…');
					output.hidden = true;
					Promise.resolve().then(work).catch(function() {
						showResult({ message: '' });
					}).finally(function() {
						busy = false;
						buttons.forEach(function(b) { b.disabled = false; });
					});
				}
			}, title);
			buttons.push(button);
			return button;
		}

		function refresh() {
			return status().then(showStatus);
		}

		function waitService(action, attempts) {
			return status().then(function(result) {
				showStatus(result);
				if (result.busy === true && attempts > 0)
					return new Promise(function(resolve) { window.setTimeout(resolve, 1250); })
						.then(function() { return waitService(action, attempts - 1); });
				const expected = action !== 'stop';
				if (result.last_service_result === 'applied' && result.running === expected)
					showResult({ message: 'service_applied' });
				else if (result.last_service_result === 'failed')
					showResult({ message: 'service_failed' });
				else
					showResult({ message: 'service_incomplete' });
			});
		}

		function svc(action) {
			return function() {
				return changeService(action).then(function(result) {
					showResult(result);
					if (result.ok === true && result.message === 'service_queued')
						return waitService(action, 46);
					return refresh();
				});
			};
		}

		function operation(op) {
			return function() {
				const token = admin.value;
				const password = secret.value;
				admin.value = '';
				secret.value = '';
				return manage(op, port.value, token, hub.value, user.value,
					(op === 'admin_password' || op === 'create_hub' || op === 'user_password') ? password : '')
					.then(showResult);
			};
		}

		function field(label, el, tip) {
			return E('label', { 'style': 'display:block;margin:.65em 0' }, [
				E('span', { 'style': 'display:inline-block;min-width:11em' }, label),
				el,
				tip ? E('small', { 'style': 'display:block' }, tip) : null
			]);
		}

		function line(children) {
			return E('p', { 'class': 'control-group' }, children);
		}

		showStatus(initial);

		return E('div', {}, [
			E('h2', {}, 'SoftEther VPN 4'),
			E('p', {}, '配置现有的 SoftEther VPN Server 4。此页面只连接路由器自身的回环地址，不更改防火墙、不开放 WAN 端口。连接前请确认现有 WAN 入站策略。'),
			E('section', { 'class': 'cbi-section' }, [
				E('h3', {}, '服务'),
				detail,
				line([
					btn('刷新状态', refresh), btn('启动', svc('start')),
					btn('停止', svc('stop')), btn('重启', svc('restart')),
					btn('设为开机启动', svc('enable')), btn('取消开机启动', svc('disable'))
				])
			]),
			E('section', { 'class': 'cbi-section' }, [
				E('h3', {}, '本机 VPN 配置'),
				E('p', {}, '请通过 HTTPS 登录路由器后再输入密码。空的当前密码仅用于尚未设置 SoftEther 管理密码的服务器。密码不会保存到 LuCI 配置，也不是路由器 root 密码。'),
				field('本机管理端口', port, '使用已启用的 SoftEther TCP 监听端口，通常为 5555。'),
				field('当前 SoftEther 管理密码', admin),
				field('虚拟 Hub 名称', hub),
				field('VPN 用户名', user),
				field('新密码', secret, '用于设置管理员密码、创建 Hub 或设置 VPN 用户密码。至少 12 字符；可用字母、数字及 _ @ % + = . , ! ? -，不能以 - 开头。'),
				line([ btn('服务器信息', operation('server_status')), btn('监听端口', operation('listeners')),
					btn('虚拟 Hub 列表', operation('hubs')), btn('用户列表', operation('users')) ]),
				line([ btn('设置管理员密码', operation('admin_password')), btn('新建 Hub', operation('create_hub')),
					btn('新建用户', operation('create_user')), btn('设置 VPN 用户密码', operation('user_password')) ]),
				notice,
				output
			])
		]);
	},

	handleSave: null,
	handleSaveApply: null,
	handleReset: null
});
