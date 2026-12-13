'use strict';
'require view';
'require ui';
'require rpc';
'require poll';

const object = 'immortal_release';
const status = rpc.declare({ object, method: 'status', expect: { '': {} } });
const check = rpc.declare({ object, method: 'check', expect: { '': {} } });
const clear = rpc.declare({ object, method: 'clear', expect: { '': {} } });
const download = rpc.declare({ object, method: 'download', params: [ 'tag' ], expect: { '': {} } });
const flash = rpc.declare({ object, method: 'flash', params: [ 'confirmation', 'backup_ack' ], expect: { '': {} } });

const text = {
	idle: '点击检查更新。默认只列出通过项目 UEFI 保配置验收的正式版本。',
	checking: '正在查询 GitHub Release 并核对项目验收文件。',
	no_eligible_update: '没有发现比当前构建更新、且具备验收证明的正式版本。测试构建、旧版和其他机型不参与比较。',
	candidate: '已找到符合条件的新版本。可以先下载到路由器内存并校验，不会刷写。',
	downloading: '正在下载镜像，关闭此页面不会中断下载。',
	validating: '正在校验镜像、分区布局及配置备份支持。',
	ready: '镜像及升级条件已通过校验。请先备份配置，再确认是否升级。',
	flashing: '正在刷写。请勿断电。',
	rebooting: '升级已提交，设备即将重启。请勿断电。',
	unsupported_platform: '无法确认当前系统属于此项目的 x86-64 UEFI/SquashFS 构建，已停止。',
	release_api_failed: '无法读取 GitHub 发布信息。请检查网络、时间、DNS 或 GitHub API 限额。',
	release_list_too_long: '发布记录超出本次查询上限，已停止。',
	release_not_verified: '正式发布信息或验收文件缺失、有变化或未通过校验，已停止。',
	insufficient_ram: '临时空间或可用内存不足。请释放内存后再试。',
	download_failed: '下载未完成，未刷写。',
	image_digest_mismatch: '镜像字节数或 SHA-256 不符，已停止。',
	unsafe_upgrade: '镜像或保留配置检查未通过：可能是分区布局不同，或无法确认配置备份。不会强刷。',
	flash_failed: '系统拒绝升级。请检查日志和磁盘，勿尝试强刷。',
	not_ready: '检查结果已过期或版本已变化，请重新检查。',
	job_interrupted: '上一次操作已中断。',
	busy: '已有更新操作正在执行。',
	state_error: '路由器无法建立安全的临时目录。',
	invalid_request: '操作参数无效.'
};
const progress = [ 'checking', 'downloading', 'validating', 'flashing', 'rebooting' ];

return view.extend({
	handleSaveApply: null,
	handleSave: null,
	handleReset: null,

	async call(fn, ...args) {
		try {
			const res = await fn(...args);
			if (!res.ok)
				throw new Error(text[res.code] || '操作未开始。');
			await this.refresh();
			return true;
		} catch (e) {
			ui.addNotification(null, E('p', {}, e.message));
			return false;
		}
	},

	async refresh() {
		const s = await status();
		const busy = progress.includes(s.phase);
		const mb = Number(s.size) > 0 ? (Number(s.size) / 1048576).toFixed(1) + ' MiB' : '';
		this.info.textContent = text[s.code] || '暂时无法读取升级状态。';
		this.current.textContent = s.current || '未知';
		this.candidate.textContent = s.tag ? s.tag + (mb ? '（' + mb + '）' : '') : '无';
		this.digest.textContent = s.sha256 || '无';
		const readonly = !L.hasViewPermission();
		this.checkButton.disabled = readonly || busy;
		this.downloadButton.disabled = readonly || busy || s.phase !== 'candidate';
		this.flashButton.disabled = readonly || busy || s.phase !== 'ready';
		this.clearButton.disabled = readonly || busy;
		this.s = s;
	},

	confirmUpgrade() {
		const tag = this.s && this.s.tag;
		if (!tag || this.s.phase !== 'ready')
			return;
		const phrase = E('input', { 'type': 'text', 'autocomplete': 'off', 'spellcheck': 'false' });
		const saved = E('input', { 'type': 'checkbox' });
		const submit = E('button', {
			'class': 'btn cbi-button-negative', 'disabled': true,
			'click': ui.createHandlerFn(this, async () => {
				if (phrase.value !== tag || !saved.checked)
					return;
				if (await this.call(flash, phrase.value, true))
					ui.hideModal();
			})
		}, '确认保留配置并升级');
		const update = () => { submit.disabled = phrase.value !== tag || !saved.checked; };
		phrase.addEventListener('input', update);
		saved.addEventListener('change', update);
		ui.showModal('准备刷写 ' + tag, [
			E('p', {}, '刷写会使路由器重启。请保持供电。保留配置不等于备份 Docker 数据或保留自行安装的软件包。'),
			E('p', {}, E('a', { 'href': L.url('admin/system/flash'), 'target': '_blank', 'rel': 'noopener' },
				'打开系统备份页面（新窗口）')),
			E('p', {}, E('label', {}, [ saved, ' 已保存配置备份' ])),
			E('p', {}, E('label', {}, [ '请完整输入版本号 ' + tag + '：', phrase ])),
			E('div', { 'class': 'right' }, [
				E('button', { 'class': 'btn', 'click': ui.hideModal }, '取消'), ' ', submit
			])
		]);
	},

	render() {
		this.info = E('p', { 'role': 'status', 'aria-live': 'polite' });
		this.current = E('span');
		this.candidate = E('span');
		this.digest = E('code', { 'style': 'overflow-wrap:anywhere' });
		this.checkButton = E('button', { 'class': 'btn cbi-button-action', 'disabled': true,
			'click': ui.createHandlerFn(this, () => this.call(check)) }, '检查更新');
		this.downloadButton = E('button', { 'class': 'btn', 'disabled': true,
			'click': ui.createHandlerFn(this, () => this.call(download, this.s.tag)) }, '下载并校验');
		this.flashButton = E('button', { 'class': 'btn cbi-button-negative', 'disabled': true,
			'click': ui.createHandlerFn(this, 'confirmUpgrade') }, '升级');
		this.clearButton = E('button', { 'class': 'btn', 'disabled': true,
			'click': ui.createHandlerFn(this, () => this.call(clear)) }, '清除缓存');
		poll.add(() => this.refresh().catch(() => {}), 3);
		this.refresh().catch(() => { this.info.textContent = '无法读取升级服务，请检查登录权限和 rpcd。'; });
		return E('div', {}, [
			E('h2', {}, '在线升级（项目 Release）'),
			E('p', {}, E('a', {
				'href': 'https://github.com/doa2011/AutoBuildImmortalWrt/releases',
				'target': '_blank', 'rel': 'noopener'
			}, 'doa2011/AutoBuildImmortalWrt')),
			this.info,
			E('p', {}, ['当前构建：', this.current]),
			E('p', {}, ['候选版本：', this.candidate]),
			E('p', {}, ['SHA-256：', this.digest]),
			E('p', {}, [this.checkButton, ' ', this.downloadButton, ' ', this.flashButton, ' ', this.clearButton])
		]);
	}
});
