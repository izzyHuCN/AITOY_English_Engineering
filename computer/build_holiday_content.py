"""Create small holiday cards only after every segment passes real nano preflight."""
from pathlib import Path
import hashlib,json,shutil
from engines import Engines,ROOT
from content_preflight import preflight_story,sentence_segments
from holiday_cards import ENGINE_ABI,VOICE

GROUPS={
'christmas':[
('meaning',['What is Christmas?','Tell me about Christmas'],[
'Christmas is a holiday on December 25. People celebrate in different ways.',
'Many Christians remember the birth of Jesus. Other families enjoy their own winter customs.',
'Some people share food or music or time together. Some people do not celebrate Christmas.',
'You can ask a family about their own customs. Listening helps us learn about each other.']),
('tree',['Why do people have Christmas trees?','Tell me about Christmas trees'],[
'Some families decorate a tree for Christmas. Each tree can look different.',
'People may use paper shapes or little lights. A grown up should help with the lights.',
'You could draw a tree with your own decorations. A drawing can be a decoration too.',
'There is no single perfect Christmas tree. Different families make different choices.']),
('gifts',['Tell me about Christmas gifts','Why do people give gifts?'],[
'A gift can show that someone is thinking of you. It does not have to cost money.',
'A drawing or a kind note can be a gift. You can ask what someone would enjoy.',
'People can choose whether to exchange gifts. A kind greeting is welcome too.',
'You can thank someone for their thought and effort. Time together can matter as well.']),
('santa',['Who is Santa?','Tell me about Santa'],[
'That name belongs to a character in Christmas stories. Different stories describe him in different ways.',
'Some families enjoy pretending that this character visits. Other families have different traditions.',
'A story can be fun without being a real event. You can ask your family about their tradition.',
'We can enjoy stories and still ask questions. You can also make up your own winter character.']),
('kindness',['How can I be kind at Christmas?','Christmas kindness'],[
'You could ask someone if they would like help. Listen to their answer first.',
'A kind action can be small and useful. You might help tidy a shared table.',
'People can want different kinds of help. Ask before touching their things.',
'You can be kind on other days too. You do not need a special holiday.']),
('music',['Tell me about Christmas music','Christmas songs'],[
'Some families enjoy songs during the Christmas season. People can like different kinds of music.',
'You could tap a gentle beat while listening. Leave room for someone who prefers quiet.',
'The music button plays our two complete tunes. It also leaves the conversation mode.',
'You can stop the music with a long music press. Music does not restart by itself.'])],
'halloween':[
('meaning',['What is Halloween?','Tell me about Halloween'],[
'Halloween is on October 31. People mark the day in different ways.',
'Some families enjoy costumes or carved pumpkins. Some people choose not to celebrate.',
'A friendly greeting can help a visitor feel welcome. Nobody has to enjoy a scary surprise.',
'You can choose a gentle way to join in. Ask your grown up about your family plans.']),
('costume',['What is a Halloween costume?','Tell me about costumes'],[
'A costume lets someone dress as a character or idea. It can be simple or detailed.',
'You could imagine an animal or a favorite color. You do not need to buy something new.',
'Ask a grown up to check that you can see clearly. Clothes should let you walk safely.',
'You can enjoy Halloween without wearing a costume. Different choices can all be welcome.']),
('pumpkin',['Tell me about Halloween pumpkins','Why do people carve pumpkins?'],[
'Some people decorate pumpkins for Halloween. A painted pumpkin can be fun too.',
'A grown up should handle sharp tools. You can help choose a face or pattern.',
'A battery light can brighten a decorated pumpkin. Ask a grown up to set it up.',
'A pumpkin face can look silly or gentle. It does not have to look frightening.']),
('treats',['What is trick or treat?','Tell me about trick or treating'],[
'Some children visit homes with their grown ups. They may ask for treats at welcome doors.',
'Stay with your trusted grown up. Follow the plan you make together.',
'Ask your grown up to check treats before eating. Do not share food without checking first.',
'A polite thank you is a good way to finish. You can also choose a different activity.']),
('feelings',['Halloween is scary','I feel scared about Halloween'],[
'You can choose a quieter activity instead. Tell a trusted grown up what feels scary.',
'A costume is something a person is wearing. You can keep your distance if you want.',
'You do not need to prove that you are brave. Your grown up can help you make a plan.',
'A gentle story or a drawing can be another choice. Different people enjoy different things.']),
('animals',['Tell me about Halloween animals','Are owls Halloween animals?'],[
'Owls and bats appear in many Halloween pictures. Real animals have their own needs.',
'Owls are birds and bats are mammals. Both can be interesting to learn about.',
'Watch wild animals from a safe distance. A grown up can help you learn more.',
'Our owl bridge story uses a toy owl. No real animal needs to join a game.'])]}
STORIES=[
('lantern_path','The Lantern Path','christmas',['lantern path','the lantern path','lantern story']),
('blue_scarf','The Blue Scarf','christmas',['blue scarf','the blue scarf','scarf story']),
('kind_pumpkin','The Kind Pumpkin','halloween',['kind pumpkin','the kind pumpkin','pumpkin story']),
('owl_bridge','The Owl Bridge','halloween',['owl bridge','the owl bridge','owl story'])]
def main():
    card=ROOT/'tf-card';reports=ROOT/'reports/holiday-preflight';reports.mkdir(exist_ok=True)
    qa=card/'common/qa';qa.mkdir(exist_ok=True)
    for name in ['index.json','questions.json']:shutil.copyfile(card/name,qa/name)
    shutil.copytree(card/'answers',qa/'answers',dirs_exist_ok=True)
    engine=Engines();catalog=[];totals={}
    try:
        for sid,title,holiday,aliases in STORIES:
            path=card/f'common/stories/{sid}.txt';report=preflight_story(path,engine)
            if sid=='lantern_path' and report['total_audio_seconds']<900:raise RuntimeError('Original long story remains shorter than900seconds')
            (reports/(sid+'.json')).write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
            segment_path=card/f'common/stories/{sid}.segments.json';segment_path.write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
            totals[sid]=report['total_audio_seconds']
            catalog.append({'story_id':sid,'title':title,'holiday':holiday,'aliases':aliases,'text':f'common/stories/{sid}.txt','segments':f'common/stories/{sid}.segments.json','source':'Original English story authored by Codex for this project,2026-11-15','rights':'Machine-assisted original text; no claim of exclusive copyright or third-party adaptation license','adapted_classic':False})
        for holiday,groups in GROUPS.items():
            directory=card/holiday;directory.mkdir(exist_ok=True);output=[]
            for topic,triggers,replies in groups:
                checked=[]
                for turn,reply in enumerate(replies):
                    temporary=reports/'dialogue-preflight-input.txt';temporary.write_text(reply,encoding='utf8')
                    result=preflight_story(temporary,engine)
                    checked.append({'turn':turn+1,'text':reply,'segments':result['segments']})
                output.append({'topic':topic,'triggers':triggers,'turns':checked})
            (directory/'dialogue.json').write_text(json.dumps({'holiday':holiday,'groups':output,'sources':['https://www.loc.gov/item/today-in-history/october-31/' if holiday=='halloween' else 'https://www.loc.gov/item/today-in-history/december-25/'],'review_status':'machine_authored_and_native_G2P_preflight; human editorial/listening pending'},ensure_ascii=False,indent=2)+'\n',encoding='utf8')
        (card/'common/catalog.json').write_text(json.dumps({'stories':catalog,'voice_id':VOICE,'engine_abi':ENGINE_ABI,'content_version':'EN-HOLIDAY-001-v1'},ensure_ascii=False,indent=2)+'\n',encoding='utf8')
    except Exception as exc:
        failure=ROOT/'reports/holiday-content-first-failure.json'
        if not failure.exists():failure.write_text(json.dumps({'error':str(exc),'resolved':False},indent=2)+'\n')
        raise
    finally:engine.close()
    for holiday in GROUPS:
        paths=[p for p in (card/'common').rglob('*') if p.is_file()]+[card/holiday/'dialogue.json']
        manifest={'product_id':'AIToy-English-Holiday','holiday_id':holiday,'locale':'en-US','voice_id':VOICE,'content_version':'EN-HOLIDAY-001-v1','engine_abi':ENGINE_ABI,'minimum_card':'4GB FAT32;8/16GB compatibility pending physical test','files':{p.relative_to(card).as_posix():hashlib.sha256(p.read_bytes()).hexdigest() for p in paths}}
        (card/holiday/'manifest.json').write_text(json.dumps(manifest,indent=2)+'\n')
    (ROOT/'reports/holiday-content-build.json').write_text(json.dumps({'story_actual_nano_seconds':totals,'stories':4,'holiday_groups':12,'holiday_turns':48,'music_tracks':2,'no_whole_story_PCM':True,'real15min_playback':'pending','human_listening':'pending'},indent=2)+'\n')
    print(totals)
if __name__=='__main__':main()
