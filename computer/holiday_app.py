"""Tkinter two-button PC prototype. Launch only when the user requests it."""
import argparse,time,tkinter as tk,uuid
from tkinter import ttk
from pathlib import Path
from holiday_runtime import HolidayRuntime
from event_log import EventLog
from runtime_lock import DemoLock
from engines import ROOT
from ui_interaction import ButtonHoldDriver,QueuedUiEvents,ControlDispatch
from button_settings import LONG_PRESS_MS
def release_if_focus_outside(window,driver):
    try:focus=window.focus_displayof()
    except (KeyError,tk.TclError):return
    if focus is None:driver.release_all('focus_lost')
def main():
    parser=argparse.ArgumentParser();parser.add_argument('--log',type=Path);parser.add_argument('--card-root',type=Path);parser.add_argument('--holiday',choices=['christmas','halloween','both'],default='both');parser.add_argument('--input-device',type=int);parser.add_argument('--output-device',type=int);parser.add_argument('--threshold',type=float,default=450);parser.add_argument('--bargein-threshold',type=float,default=350);parser.add_argument('--bargein-preroll-ms',type=int,default=240);parser.add_argument('--save-asr-samples',action='store_true');a=parser.parse_args()
    lock=DemoLock();log=EventLog(a.log,source_mode='holiday_dual_button_microphone');bridge=QueuedUiEvents(log)
    emit=bridge.emit
    window=tk.Tk();window.title('AIToy Holiday — EN-STORY-004');window.geometry('920x720')
    tk.Label(window,text='英文节日 / 故事玩偶',font=('Segoe UI',19)).pack(pady=8)
    tk.Label(window,text=f'音乐：短按开/切，长按停止；播放中可说 stop / continue / bye bye   对话：长按开/关；播放时短按一次：停声、说“I am listening.”并直接进入对话\n长按需持续{LONG_PRESS_MS/1000:g}秒；不需要唤醒词。按键开启后才使用音频设备。').pack()
    frame=tk.Frame(window);frame.pack(pady=14)
    capture_dir=ROOT/'output/asr-captures'/uuid.uuid4().hex if a.save_asr_samples else None
    runtime=HolidayRuntime(emit,a.holiday,a.input_device,a.output_device,a.threshold,card_root=a.card_root,asr_capture_dir=capture_dir,bargein_threshold=a.bargein_threshold,bargein_preroll_ms=a.bargein_preroll_ms)
    if capture_dir:tk.Label(window,text='本轮已开启本地ASR诊断录音：仅保存每次收音片段（最多8秒），不上传。',fg='#9b3d12').pack()
    if runtime.dialogue.cards[runtime.selected_holiday].get('usage')=='private_engineering_sample':
        window.title('AIToy — '+runtime.dialogue.cards[runtime.selected_holiday].get('content_version','EN-STORY-004')+' 研发样品')
        notice='内部研发样品：音乐及文本尚待适龄与听审确认'
        if any(str(t.get('child_listening_approval','')).startswith('hold_') for t in runtime.music):notice+='；含成人歌词曲目，请先由成人试听'
        tk.Label(window,text=notice,fg='#9b3d12').pack()
    controls=ControlDispatch(runtime.handle,emit);feedback={}
    catalog_frame=tk.Frame(window);catalog_frame.pack(pady=5)
    stories=runtime.dialogue.catalog
    tk.Label(catalog_frame,text=f'本卡实际内容：{len(stories)}篇故事／{len(runtime.music)}首音乐；直接点播用于验证播放，不计作ASR成功。').pack()
    names=runtime.dialogue.media_names
    def call_name(kind,ident,original):
        return names.by_id[(kind,ident)]['call_name'] if names else original
    def story_label(x):
        seconds=int(x.get('duration_seconds',0));duration=f'  [{seconds//3600}:{seconds%3600//60:02d}:{seconds%60:02d}]' if seconds else ''
        return x['story_id']+'  '+call_name('story',x['story_id'],x['title'])+duration
    catalog_choice=ttk.Combobox(catalog_frame,state='readonly',width=68,values=[story_label(x) for x in stories]);catalog_choice.pack(side='left',padx=6)
    if stories:catalog_choice.current(0)
    def play_selected():
        index=catalog_choice.current()
        if 0<=index<len(stories):controls.post('CatalogStory:'+stories[index]['story_id'])
    tk.Button(catalog_frame,text='直接点播故事',command=play_selected,state='normal' if stories else 'disabled').pack(side='left')
    tk.Button(catalog_frame,text='下一篇故事',command=lambda:controls.post('CatalogNextStory'),state='normal' if stories else 'disabled').pack(side='left',padx=4)
    music_frame=tk.Frame(window);music_frame.pack(pady=5)
    music_choice=ttk.Combobox(music_frame,state='readonly',width=68,values=[x.get('music_id','')+'  '+call_name('music',x['music_id'],x['title'])+' — '+x.get('artist','')+(' [临时现场版]' if x.get('temporary_live_sample',False) else '') for x in runtime.music]);music_choice.pack(side='left',padx=6)
    if runtime.music:music_choice.current(0)
    def play_selected_music():
        index=music_choice.current()
        if 0<=index<len(runtime.music):controls.post('CatalogMusic:'+runtime.music[index]['music_id'])
    tk.Button(music_frame,text='直接播放音乐',command=play_selected_music,state='normal' if runtime.music else 'disabled').pack(side='left')
    tk.Label(window,text='故事播完回到收音；“下一篇故事”按目录顺序选择。音乐按目录顺序连播，短按音乐键切下一首。').pack()
    if names:tk.Label(window,text='英文点播：First story / Story one / First song / Play Hotel California；名字不清楚时先确认。').pack()
    def show_hold(name,stage,elapsed):
        label,bar=feedback[name];bar['value']=min(LONG_PRESS_MS,elapsed)
        if stage=='holding':label.config(text=f'按住 {elapsed/1000:.1f} / {LONG_PRESS_MS/1000:.1f} 秒',fg='#333333')
        elif stage in ('triggered','released_long'):label.config(text='已触发，可以松开',fg='#16813c')
        else:label.config(text='短按',fg='#333333');bar['value']=0
    driver=ButtonHoldDriver(window,controls.post,show_hold,emit)
    for name,label in [('Music','音乐 Music'),('Talk','对话 Talk')]:
        column=tk.Frame(frame);column.pack(side='left',padx=12)
        button=tk.Button(column,text=label,width=22,height=4,font=('Segoe UI',16));button.pack()
        hold_label=tk.Label(column,text=f'按住{LONG_PRESS_MS/1000:g}秒触发长按');hold_label.pack();bar=ttk.Progressbar(column,maximum=LONG_PRESS_MS,length=230);bar.pack();feedback[name]=(hold_label,bar)
        button.bind('<ButtonPress-1>',lambda e,n=name:driver.press(n));button.bind('<ButtonRelease-1>',lambda e,n=name:driver.release(n))
        button.bind('<KeyPress-space>',lambda e,n=name:driver.press(n));button.bind('<KeyRelease-space>',lambda e,n=name:driver.release(n))
    def release_all(event=None):
        driver.release_all()
    def focus_lost(event):
        # Moving focus between our own buttons must not fabricate a release.
        window.after_idle(lambda:release_if_focus_outside(window,driver))
    window.bind_all('<ButtonRelease-1>',release_all,add='+');window.bind('<FocusOut>',focus_lost)
    emit('ui_input_ready',ui_revision='EN-HOLIDAY-004',long_threshold_ms=LONG_PRESS_MS,independent_deadline=True,visible_hold_progress=True,control_and_log_IO_off_Tk_thread=True)
    status=tk.StringVar(value=f'对话关闭；长按对话按钮{LONG_PRESS_MS/1000:g}秒开启。');tk.Label(window,textvariable=status,font=('Segoe UI',12)).pack()
    text=tk.Text(window,height=19,wrap='word');text.pack(fill='both',expand=True,padx=12,pady=8)
    def tick():
        for record in bridge.drain_render():
            if record['event'] in ['button_event','listening','decision','actual_microphone_asr','error','music_started','pipeline_finished','talk_notice_started','talk_notice_finished','talk_notice_cancelled','catalog_story_requested','catalog_story_started','catalog_story_finished','catalog_music_requested']:
                text.insert('end',str(record)+'\n');text.see('end')
        if int(text.index('end-1c').split('.')[0])>500:text.delete('1.0','100.0')
        state=runtime.controller.snapshot();message=f"模式：{state['mode']}  对话：{state['talk']}  generation：{state['generation']}"
        if bridge.log_dropped or bridge.log_error:message+='  日志后台阻塞或异常，本轮日志不完整'
        if controls.error:message+='  '+controls.error
        status.set(message)
        window.after(15,tick)
    def close():
        if not controls.close():status.set('正在等待音频控制释放，请稍候');window.after(100,close);return
        try:runtime.close()
        finally:bridge.close();lock.close();window.destroy()
    window.protocol('WM_DELETE_WINDOW',close);window.after(15,tick);window.mainloop()
if __name__=='__main__':main()
