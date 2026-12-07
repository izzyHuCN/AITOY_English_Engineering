"""Tkinter two-button PC prototype. Launch only when the user requests it."""
import argparse,time,tkinter as tk
from tkinter import ttk
from pathlib import Path
from holiday_runtime import HolidayRuntime
from event_log import EventLog
from runtime_lock import DemoLock
from engines import ROOT
from ui_interaction import ButtonHoldDriver,QueuedUiEvents,ControlDispatch
from button_settings import LONG_PRESS_MS
def main():
    parser=argparse.ArgumentParser();parser.add_argument('--log',type=Path);parser.add_argument('--card-root',type=Path);parser.add_argument('--holiday',choices=['christmas','halloween'],default='christmas');parser.add_argument('--input-device',type=int);parser.add_argument('--output-device',type=int);parser.add_argument('--threshold',type=float,default=450);a=parser.parse_args()
    lock=DemoLock();log=EventLog(a.log,source_mode='holiday_dual_button_microphone');bridge=QueuedUiEvents(log)
    emit=bridge.emit
    window=tk.Tk();window.title('AIToy Holiday — EN-HOLIDAY-004');window.geometry('880x620')
    tk.Label(window,text='英文节日 / 故事玩偶',font=('Segoe UI',19)).pack(pady=8)
    tk.Label(window,text=f'音乐：短按开/切，长按停止   对话：长按开/关，短按停声转收音或提交\n长按需持续{LONG_PRESS_MS/1000:g}秒；不需要唤醒词。按键开启后才使用音频设备。').pack()
    frame=tk.Frame(window);frame.pack(pady=14)
    runtime=HolidayRuntime(emit,a.holiday,a.input_device,a.output_device,a.threshold,card_root=a.card_root)
    if runtime.dialogue.cards[a.holiday].get('usage')=='private_engineering_sample':
        window.title('AIToy — EN-PROTOTYPE-001 研发样品')
        tk.Label(window,text='内部研发样品：音乐及文本尚待适龄与听审确认',fg='#9b3d12').pack()
    controls=ControlDispatch(runtime.handle,emit);feedback={}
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
        window.after_idle(lambda:driver.release_all('focus_lost') if window.focus_displayof() is None else None)
    window.bind_all('<ButtonRelease-1>',release_all,add='+');window.bind('<FocusOut>',focus_lost)
    emit('ui_input_ready',ui_revision='EN-HOLIDAY-004',long_threshold_ms=LONG_PRESS_MS,independent_deadline=True,visible_hold_progress=True,control_and_log_IO_off_Tk_thread=True)
    status=tk.StringVar(value=f'对话关闭；长按对话按钮{LONG_PRESS_MS/1000:g}秒开启。');tk.Label(window,textvariable=status,font=('Segoe UI',12)).pack()
    text=tk.Text(window,height=23,wrap='word');text.pack(fill='both',expand=True,padx=12,pady=8)
    def tick():
        for record in bridge.drain_render():
            if record['event'] in ['button_event','listening','decision','actual_microphone_asr','error','music_started','pipeline_finished','talk_notice_started','talk_notice_finished','talk_notice_cancelled']:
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
