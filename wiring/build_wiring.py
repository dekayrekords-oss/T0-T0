"""Editable, vector wiring plan. Physical hardware has not been commissioned."""
from pathlib import Path
import json
from reportlab.pdfgen import canvas
from reportlab.lib.colors import HexColor
from reportlab.platypus import Paragraph
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.enums import TA_LEFT
from pypdf import PdfReader

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / 'output/pdf'
OUT.mkdir(parents=True, exist_ok=True)
PDF = OUT / 'Toto_Battery_and_Electronics_Wiring_DRAFT.pdf'
W,H = 792,612
C = canvas.Canvas(str(PDF), pagesize=(W,H))
C.setTitle('Toto - battery and electronics wiring plan - draft')
C.setAuthor('Toto project')
INK='#152639'; MUTED='#52677b'; RED='#c94343'; BLACK='#25313c'
BLUE='#2578b8'; PURPLE='#7859a6'; AMBER='#a76708'; GREEN='#228374'
def text(x,y,s,size=10,color=INK,bold=False):
    C.setFillColor(HexColor(color));C.setFont('Helvetica-Bold' if bold else 'Helvetica',size)
    C.drawString(x,H-y,s)
def para(x,y,w,s,size=10,color=INK):
    p=Paragraph(s,ParagraphStyle('p',fontName='Helvetica',fontSize=size,leading=size*1.35,textColor=HexColor(color),alignment=TA_LEFT))
    _,h=p.wrap(w,1000);p.drawOn(C,x,H-y-h);return h
def line(points,color=BLUE,width=1.7,dash=False,arrow=False):
    C.setStrokeColor(HexColor(color));C.setLineWidth(width);C.setDash(4,3) if dash else C.setDash()
    path=C.beginPath();path.moveTo(points[0][0],H-points[0][1])
    for x,y in points[1:]:path.lineTo(x,H-y)
    C.drawPath(path);C.setDash()
    if arrow:
        x,y=points[-1];px,py=points[-2]
        if x!=px:sgn=1 if x>px else -1;tri=[(x,y),(x-5*sgn,y-3),(x-5*sgn,y+3)]
        else:sgn=1 if y>py else -1;tri=[(x,y),(x-3,y-5*sgn),(x+3,y-5*sgn)]
        p=C.beginPath();p.moveTo(tri[0][0],H-tri[0][1]);[p.lineTo(a,H-b) for a,b in tri[1:]];p.close()
        C.setFillColor(HexColor(color));C.drawPath(p,fill=1,stroke=0)
def box(x,y,w,h,title,body='',color=BLUE,draft=False):
    C.setFillColor(HexColor('#f4f7fa'));C.setStrokeColor(HexColor(color));C.setLineWidth(1)
    C.setDash(4,3) if draft else C.setDash();C.roundRect(x,H-y-h,w,h,7,fill=1,stroke=1);C.setDash()
    text(x+10,y+19,title,10.5,color,True)
    if body:para(x+10,y+27,w-20,body,9)
def note(y,title,body,color=AMBER):
    box(28,y,736,58,title,body,color)
def heading(n,title,subtitle):
    C.setFillColor(HexColor('#ffffff'));C.rect(0,0,W,H,fill=1,stroke=0)
    text(28,35,'TOTO / WIRING PLAN',10,MUTED,True)
    text(28,62,title,22,INK,True)
    para(28,75,736,subtitle,10,MUTED)
    line([(28,107),(764,107)],'#dbe3eb',1)
    text(28,591,'DRAFT v1 | 10 Oct 2026 | Orin Nano Super + ST3215 confirmed; power hardware pending',8,MUTED)
    text(718,591,f'{n} / 5',9,MUTED)
def table(x,y,width,cols,rows,font=9,row_min=24):
    widths=[width*a for a in cols];cy=y
    for i,row in enumerate(rows):
        ps=[];rh=row_min
        for s,ww in zip(row,widths):
            p=Paragraph(str(s),ParagraphStyle('t',fontName='Helvetica-Bold' if i==0 else 'Helvetica',fontSize=font,leading=font*1.3,textColor=HexColor(INK)))
            _,hh=p.wrap(ww-14,500);ps.append((p,hh));rh=max(rh,hh+12)
        C.setFillColor(HexColor('#e7eef5' if i==0 else ('#f5f8fb' if i%2 else '#ffffff')))
        C.rect(x,H-cy-rh,width,rh,fill=1,stroke=0)
        xx=x
        for (p,hh),ww in zip(ps,widths):p.drawOn(C,xx+7,H-cy-6-hh);xx+=ww
        line([(x,cy+rh),(x+width,cy+rh)],'#dbe3eb',.5);cy+=rh
    return cy

# 1: Power topology. Net labels intentionally replace long crossing ground wires.
heading(1,'Battery and power distribution','M18 runs the added electronics. The Roomba retains its own battery and charging system. Red arrows are positive power; G0 is the auxiliary negative return.')
box(28,127,98,75,'M18 battery','18V nominal<br/>Full-charge voltage must be verified.',RED)
box(148,127,104,75,'M18 cradle','Electrical contacts / adapter<br/>Verify B+ and B-.',RED,True)
box(274,127,79,75,'F0 fuse','Close to B+<br/>Rating TBD.',RED,True)
box(375,127,114,75,'Low-V cutoff','M18-compatible LVD<br/>Threshold / current TBD.',AMBER,True)
box(511,127,93,75,'Main switch','DC rated<br/>All aux power.',RED,True)
box(626,127,138,75,'P0 protected +','Branch fuse block<br/>Ratings / wiring TBD.',RED,True)
for a,b in [(126,148),(252,274),(353,375),(489,511),(604,626)]:line([(a,162),(b,162)],RED,2,arrow=True)
line([(200,202),(200,218),(690,218)],BLACK,2)
text(235,214,'B- -> G0 negative distribution; no fuse in this return',9,BLACK)
text(29,231,'Cradle may be only a holder; it needs suitable electrical contacts.',8,MUTED)
branches=[
 (239,'F1 -> 19V BUCK-BOOST','Dedicated Jetson supply; ~65W class design target.<br/>Input range must include the whole M18 discharge range.','JETSON ORIN NANO SUPER','19V -> 5.5 x 2.5mm center-positive DC plug.<br/>Keep jack current within 3.5A. USB-C is data only.'),
 (317,'F2 -> 12V HIGH-CURRENT REGULATOR','Servo rail. Five ST3215 stalls total 13.5A.<br/>Supply, contacts and cable distribution must support peaks.','SERVO POWER DISTRIBUTION','Hardware servo cutoff / E-stop -> 12V bus.<br/>Separate rated power injections to all five servos; driver also gets 12V.'),
 (395,'F3 -> KINECT POWER CONVERTER','Separate branch. Output must match your Kinect<br/>and its USB/power adapter label; exact model pending.','KINECT + ORIGINAL USB ADAPTER','For Kinect v1, plan for its matching 12V supply.<br/>Use the correct proprietary power/USB adapter; no guessed plug pinout.'),
 (473,'F4 -> HW-319 / LM2596, OPTIONAL','5V proposed for an externally powered USB hub.<br/>Verify loaded output and temperature; module capacity unknown.','POWERED USB HUB, IF COMPATIBLE','Only to the hub\'s specified external power input.<br/>Hub must prevent upstream 5V backfeed; never inject into a USB data cable.')]
for y,t,b,lt,lb in branches:
    text(28,y+30,'P0',10,RED,True);text(28,y+46,'G0',9,BLACK)
    line([(49,y+27),(91,y+27)],RED,2,arrow=True)
    line([(49,y+44),(91,y+44)],BLACK,1.4)
    box(91,y,282,67,t,b,AMBER,True)
    line([(373,y+28),(409,y+28)],RED,2,arrow=True)
    line([(373,y+44),(409,y+44)],BLACK,1.4)
    box(409,y,355,67,lt,lb,BLUE,True)
text(28,561,'All paired black returns connect to G0. Never join M18 positive to Roomba battery positive or its dock.',9,RED,True)
C.showPage()

# 2: Signal system and original Roomba power.
heading(2,'Data, control and the Roomba battery','Blue lines are USB/data bundles, not standalone power wiring. Purple lines are 3.3V header signals. Dashed boxes identify proposed or unverified hardware.')
box(28,126,165,77,'JETSON HOST','Orin Nano Super confirmed<br/>19V input from page 1<br/>Keep verified USB device identities.',BLUE)
box(250,126,175,65,'KINECT ADAPTER','Jetson USB data -> Kinect USB.<br/>External matching power: page 1.',BLUE,True)
line([(193,157),(250,157)],BLUE,1.7,arrow=True)
box(250,215,145,293,'POWERED USB HUB','External 5V input only if<br/>the hub specifies it.<br/><br/>Four USB devices shown.<br/>Use a compatible powered hub<br/>with upstream backfeed protection.',BLUE,True)
line([(110,203),(110,245),(250,245)],BLUE,1.7,arrow=True);text(130,239,'USB',9,BLUE)
for y,t,b in [
 (216,'F3 + EXISTING SERIAL BRIDGE','Existing CP2102 path -> configured MSP UART.<br/>3.3V UART signal levels; board power source must be verified.'),
 (291,'LD19 + EXISTING USB BRIDGE','Keep the verified CP2102 LiDAR adapter.<br/>Power via its matching adapter; do not add a second 5V source.'),
 (366,'ROOMBA USB / OI CABLE','Existing FTDI cable -> Mini-DIN serial port.<br/>Roomba OI uses 5V TTL; use a suitable interface cable.'),
 (441,'ST3215 BUS SERVO ADAPTER','USB-capable half-duplex ST-series adapter.<br/>12V external power; separate rated servo power distribution.')]:
    box(471,y,293,64,t,b,BLUE,True)
    line([(395,y+30),(471,y+30)],BLUE,1.7,arrow=True)
box(28,279,165,64,'ROUND GC9A01 SCREEN','SPI + GPIO, page 3.<br/>3.3V power through HW-903 CH1, page 4.',PURPLE,True)
line([(61,203),(61,279)],PURPLE,1.7,arrow=True)
box(28,363,165,64,'HW-903B MONITOR','I2C + 3.3V logic.<br/>CH1: screen; CH2/3 unused.<br/>Board topology must be verified.',PURPLE,True)
line([(28,184),(14,184),(14,393),(28,393)],PURPLE,1.7,arrow=True)
box(28,452,165,56,'PHONE / MEOW','Wi-Fi link to host.<br/>Phone charging not yet specified.',GREEN)
line([(193,189),(210,189),(210,480),(193,480)],GREEN,1.2,True)
box(28,525,203,47,'STOCK ROOMBA BATTERY','Original pack -> original Roomba electronics.',RED)
box(309,525,230,47,'ROOMBA 531 BASE','Wheels, encoders, bump/cliff sensors + charging.',BLUE)
line([(231,548),(309,548)],RED,2,arrow=True)
line([(764,398),(777,398),(777,516),(424,516),(424,525)],BLUE,1.7,arrow=True)
para(557,526,207,'Roomba dock charges its stock battery only. Remove M18 and charge it with its proper charger. The servo cutoff does not stop the Roomba wheels.',8.5,AMBER)
C.showPage()

# 3: Exact Orin pins (not broad Pi-compatible assumptions).
heading(3,'Orin header and serial connection schedule','Physical connector pin numbers, not BCM numbers. Applies only to the NVIDIA Orin Nano developer-kit carrier J12. Locate pin 1 from its carrier marking.')
rows=[['Jetson J12 pin','Connect to','Purpose / condition'],
 ['1: 3.3V','HW-903B VIN1+','Screen power source through CH1. No external supply on J12 power pins.'],
 ['17: 3.3V','HW-903B VS and VPU','Monitor logic supply. Confirm the module pull-ups are at 3.3V.'],
 ['6: GND','HW-903B GND and screen GND','Shared signal/power return; aux returns go to G0.'],
 ['3: I2C1 SDA','HW-903B SDA','I2C data. Check Linux bus ID on the actual host.'],
 ['5: I2C1 SCL','HW-903B SCL','I2C clock. All signal pull-ups must be 3.3V.'],
 ['19: SPI0 MOSI','Screen SDA','Display write data. This screen\'s SDA is SPI, not I2C.'],
 ['23: SPI0 SCK','Screen SCL','Display clock. This screen\'s SCL is SPI, not I2C.'],
 ['24: SPI0 CS0','Screen CS','Chip select. Enable SPI0 through the Orin pin configuration.'],
 ['22: GPIO (PY.01)','Screen DC','Proposed output GPIO; leave SPI1 disabled on this pin.'],
 ['29: GPIO (PQ.05)','Screen RES','Proposed output GPIO; configure reset in the display driver.'],
 ['HW-903B VIN1-','Screen VCC and BLK','Proposed 3.3V always-on backlight. Confirm AITRIP module supports this; no raw LED current through GPIO.'],
 ['J12 pin 21: MISO','Not connected','The display is write-only. Pin 2/4 5V are not used here.']]
yy=table(28,121,736,[.20,.27,.53],rows,9,22)
para(28,yy+12,736,'Before attaching the screen: confirm VCC/BLK behavior on your exact AITRIP board and test short SPI wires. NVIDIA header GPIOs have weak buffered drive. Software must use the configured Orin GPIO identities; Raspberry Pi BCM numbers are not interchangeable.',9,AMBER)
text(28,yy+54,'ROOMBA MINI-DIN: use the existing interface cable',11,BLUE,True)
para(28,yy+62,736,'Female socket pin numbers from the iRobot OI manual: 3 = Roomba RX (adapter TX), 4 = Roomba TX (adapter RX), 6/7 = GND. Pins 1/2 = raw Roomba battery positive: leave unused in this plan. Pin 5 = BRC: preserve only the existing cable\'s verified wake circuit. Verify connector viewing direction before wiring.',8.5)
para(28,yy+105,736,'F3: preserve its existing MSP-enabled UART and cable. USB-serial TX -> F3 RX, RX -> F3 TX, and GND -> GND. The configured UART number, connector orientation and single board power source are not established by these notes; do not select random F3 pads or connect two 5V supplies.',8.5,AMBER)
C.showPage()

# 4: Power-monitor insertion and servo details.
heading(4,'Power monitor and servo wiring','The HW-903B measures small loads. The servo supply bypasses this board. Green is the half-duplex servo data bus; connector labels take priority over wire colors.')
text(28,129,'HW-903B CH1: screen positive passes through its shunt',12,BLUE,True)
box(28,150,128,58,'ORIN J12 PIN 1','3.3V from powered host',RED)
box(227,150,237,58,'HW-903B CHANNEL 1','VIN1+ -> R100 shunt -> VIN1-<br/>Both terminals are in the positive wire.',AMBER,True)
box(536,150,228,58,'GC9A01 SCREEN','VIN1- -> VCC + BLK (conditional)<br/>Screen GND -> J12 GND',PURPLE,True)
line([(156,178),(227,178)],RED,2,arrow=True)
line([(464,178),(536,178)],RED,2,arrow=True)
para(28,220,736,'VIN1- is the load-side positive connection, not ground. VS and VPU use 3.3V; SDA/SCL connect to J12 pins 3/5. Leave CH2/CH3 and TC/WAR/CRI/PV unconnected. With power removed, check whether channel positives are linked on this module; never connect different voltage rails to shared inputs.',10)
para(28,274,736,'R100 normally denotes 0.1 ohm. The INA3221 shunt measurement range is approximately +/-163.8mV, so a 0.1-ohm shunt reaches its measurement limit near 1.64A. That is a measurement limit, not a safe board current rating. Keep Jetson, Kinect and servo power out of this monitor.',10,AMBER)
text(28,337,'ST3215 x5: separate power injections + shared data',12,BLUE,True)
box(28,352,170,72,'12V SERVO SUPPLY','F2 branch + hardware cutoff.<br/>Rated positive/negative distribution.<br/>Return directly to G0.',RED,True)
box(260,352,195,72,'BUS SERVO ADAPTER','USB data from hub.<br/>12V powers adapter.<br/>D = half-duplex servo bus.',BLUE,True)
box(521,352,243,72,'SERVOS: IDs 1, 2, 3, 4, 5','Each gets 12V, GND and D.<br/>Set unique IDs one servo at a time.<br/>No PCA9685 for ST3215 bus servos.',GREEN,True)
line([(198,372),(260,372)],RED,2,arrow=True)
line([(110,424),(110,440),(640,440),(640,424)],RED,2,arrow=True)
text(209,436,'Separate rated power taps; not all current through adapter or tiny daisy cables',8.5,RED)
line([(455,402),(521,402)],GREEN,1.7,arrow=True)
text(466,390,'D + GND',8.5,GREEN)
para(28,455,736,'Five servos can demand 5 x 2.7A = 13.5A at stall (162W at 12V). Size the regulator, cradle contacts, cutoff, fuse coordination and cable paths for the allowed peak and duty cycle. A ~15A peak-capable supply is a starting design target, not a verified part selection. Do not expect the HW-319 module to supply this rail.',10)
para(28,515,736,'If using MG996R instead: use a separate regulated 6V supply, an I2C PWM driver such as PCA9685, and individual PWM signal wires. Do not connect MG996R to the 12V ST3215 branch. The older servo design is an alternative, not an additional load in this plan.',9,AMBER)
C.showPage()

# 5: Practical completion requirements and references.
heading(5,'Connections to finish before assembly','This is a complete system layout, with unknown parts left explicit. It is not an energize-ready harness schedule until the marked hardware and measured loads are confirmed.')
rows=[['Item','What this drawing specifies','What still needs confirmation'],
 ['M18 cradle / pack','B+ -> F0 -> LVD -> main switch -> P0; B- -> G0.','Cradle electrical model, pack model, polarity, contact rating; whether verified cutoff is already included.'],
 ['Protection + wiring','Main fuse at cradle, branch fuses F1-F4, servo cutoff.','Fuse amperages, DC switch/cutoff rating and wire gauges based on selected parts, lengths and peak load.'],
 ['Jetson branch','Regulated 19V buck-boost; 5.5 x 2.5mm center-positive plug.','Actual Orin carrier, converter input range and output capability; total profile/USB load within jack rating.'],
 ['Servo branch','12V for five ST3215; rated separate power taps.','Actual servo model and USB adapter; connector D/V/G order, power-distribution ratings and voltage polarity.'],
 ['Kinect branch','Correct external power/USB adapter, separate converter.','Kinect generation and adapter label. Do not substitute a guessed proprietary connector pinout.'],
 ['USB hub / HW-319','Optional 5V supply into a compatible powered hub.','Hub input voltage/current, upstream power isolation; converter output under load and temperature.'],
 ['Screen + HW-903B','3.3V screen branch through CH1; 3.3V I2C logic.','AITRIP VCC/BLK circuit; module shunt values and linked inputs; pinmux/software support.']]
yy=table(28,121,736,[.17,.40,.43],rows,9,27)
para(28,yy+10,736,'Grounds: converters, hub, servo distribution and monitor share auxiliary G0. The existing non-isolated Roomba USB/OI cable may also bond Roomba negative to host ground. Use that verified signal reference; do not add a battery-current return through the OI cable. Battery positives stay separate. Charge M18 off the robot with its matching charger.',9)
text(28,yy+68,'Reference sources / facts checked',10,BLUE,True)
sources=[
 ('NVIDIA Orin carrier: header pins, 3.3V logic, 9-20V input, jack polarity / 3.5A limit','https://developer.nvidia.com/downloads/assets/embedded/secure/jetson/orin_nano/docs/jetson_orin_nano_devkit_carrier_board_specification_sp.pdf'),
 ('Waveshare ST3215: 12V recommended; 2.7A stall; serial bus / unique IDs','https://www.waveshare.com/wiki/ST3215_Servo'),
 ('TI INA3221: VS, high-side shunts, I2C and +/-163.8mV measurement range','https://www.ti.com/lit/ds/symlink/ina3221.pdf'),
 ('TI LM2596: step-down function; IC rating does not qualify the photographed module','https://www.ti.com/product/LM2596'),
 ('iRobot Roomba 500 OI: original manufacturer manual, hosted by CPS-VO','https://cps-vo.org/sites/cps-vo.org/files/cpsvo_file_nodes/iRobot_Roomba_500_Open_Interface_Specpdf.pdf'),
 ('GC9A01 reference module, not proof of the AITRIP circuit','https://www.lcdwiki.com/1.28inch_IPS_Module'),
 ('TowerPro MG996R: older 6V servo alternative only','https://towerpro.com.tw/product/mg996r/'),
]
sy=yy+78
for label,url in sources:
    h=para(28,sy,736,f'<a href="{url}" color="#2578b8">{label}</a>',7.8);sy+=h+2
para(28,sy+1,736,'Local evidence: F3_TELEMETRY.md, HARDWARE_TESTS.md, cad/curved_phone_neck/design_spec.json and PCB photos. Cradle, hub, converters and servo interface remain proposed parts.',7.5,MUTED)
C.showPage();C.save()

reader=PdfReader(PDF)
assert len(reader.pages)==5
for page in reader.pages:assert len(page.extract_text())>500
manifest={'file':str(PDF),'pages':5,'status':'draft - power hardware confirmation required','confirmed':['Orin Nano Super','5 x 12V ST3215 bus servos'],'assumptions':['NVIDIA reference carrier for Orin','M18 auxiliary battery separate from stock Roomba battery'],'no_physical_wiring_or_power_test':True,'checks':['5-page PDF opens','text extraction on every page','hardware limits checked against listed sources'],'unresolved':['M18 cradle and protection details','converter/hub part numbers','Kinect generation and adapter','F3 configured UART/power connector','AITRIP screen input circuit','HW-903B channel topology','fuse amperages and wire gauges']}
(ROOT/'wiring/validation.json').write_text(json.dumps(manifest,indent=2))
print(json.dumps({'pdf':str(PDF),'pages':len(reader.pages),'bytes':PDF.stat().st_size}))
