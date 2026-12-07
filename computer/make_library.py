"""Create the reviewable, small English text library and separate retrieval index."""
from pathlib import Path
import hashlib,json,re
ROOT=Path(__file__).resolve().parent/'tf-card'
ITEMS=[
('identity','name',['What is your name?','Who are you?','What should I call you?'],'You can call me Buddy. I am a toy companion.'),
('identity','human',['Are you a real person?','Are you human?','Are you a person?'],'I am a toy, so I do not have a human body or a human life.'),
('identity','thanks',['Thank you.','Thanks Buddy.','Thanks for your help.'],'You are welcome. I am glad to help.'),
('identity','hello',['Hello.','Hi Buddy.','Good morning.'],'Hello! It is nice to talk with you.'),
('everyday','help',['What can you do?','How can you help me?','What can we talk about?'],'We can talk about animals, space, feelings, and simple math.'),
('everyday','day',['How are you?','How are you doing?','Are you doing well?'],'I am ready to chat. How are you feeling today?'),
('everyday','food',['What did I eat today?','What was my dinner?','What did I have for lunch?'],'I do not know what you ate. You can tell me about it.'),
('everyday','weather',['What is the weather today?','Is it raining outside?','Is it sunny outside?'],'I cannot check the weather outside. You could look out of a window with a grown up.'),
('feelings','sad',['I feel sad.','I am feeling sad.','I am unhappy.'],'I am sorry you feel sad. You can tell a trusted grown up how you feel.'),
('feelings','angry',['I feel angry.','I am mad.','I am feeling angry.'],'It is okay to feel angry. Try a slow breath and give yourself some space.'),
('feelings','scared',['I feel scared.','I am afraid.','I feel frightened.'],'You can stay near a trusted grown up. Tell them what is making you feel scared.'),
('feelings','happy',['I feel happy.','I am excited.','I am feeling happy.'],'That sounds lovely. What made you smile?'),
('space','sun',['What is the Sun?','Tell me about the Sun.','Is the Sun a star?'],'The Sun is a star. Its light and heat help life on Earth.'),
('space','moon',['What is the Moon?','Tell me about the Moon.','What does the Moon go around?'],'The Moon is Earth\'s natural satellite. It travels around Earth.'),
('space','mars',['Why is Mars red?','What makes Mars look red?','Why does Mars look red?'],'Rust in the dust on Mars makes the planet look red.'),
('space','earth',['What planet do we live on?','Where do humans live?','What is our home planet?'],'We live on Earth. Earth has land, water, and air.'),
('animals','penguin',['Can penguins fly?','Do penguins fly?','Are penguins able to fly?'],'Penguins cannot fly through the air. Their wings help them swim.'),
('animals','whale',['Are whales fish?','Is a whale a fish?','What kind of animal is a whale?'],'Whales are mammals. They breathe air and feed milk to their babies.'),
('animals','spider',['How many legs does a spider have?','How many legs do spiders have?','Tell me the number of spider legs.'],'A spider has eight legs. Spiders are not insects.'),
('animals','bee',['Why do bees visit flowers?','What do bees collect from flowers?','Why do bees go to flowers?'],'Bees collect nectar and pollen from flowers. They also help many plants make seeds.'),
('math','zero',['What is zero?','What does zero mean?','Tell me about the number zero.'],'Zero means none of something. It is also a number.'),
('math','even',['What is an even number?','What does even number mean?','Explain even numbers.'],'An even number can be split into two equal whole number groups. Two, four, and six are even numbers.'),
('math','add',['What does addition mean?','What is addition?','Explain addition.'],'Addition means putting amounts together. Two plus three equals five.'),
('math','multiply',['What is multiplication?','What does multiplication mean?','Explain multiplication.'],'Multiplication can count equal groups. Three groups of two make six.'),
]
def main():
    index=[]
    for domain,name,questions,answer in ITEMS:
        aid=f'{domain}.{name}';directory=ROOT/'answers'/domain;directory.mkdir(parents=True,exist_ok=True)
        p=directory/(name+'.txt');p.write_text(answer+'\n',encoding='utf-8')
        index.append({'answer_id':aid,'domain':domain,'questions':questions,'path':p.relative_to(ROOT).as_posix(),'sha256':hashlib.sha256(p.read_bytes()).hexdigest()})
    (ROOT/'questions.json').write_text(json.dumps([{'answer_id':x['answer_id'],'questions':x['questions']} for x in index],ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    (ROOT/'index.json').write_text(json.dumps({'version':1,'topics':24,'questions':72,'storage':'PC logical TF directory; physical TF untested','entries':index},ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    print('Created 24 topics / 72 questions / 6 domains')
if __name__=='__main__':main()
