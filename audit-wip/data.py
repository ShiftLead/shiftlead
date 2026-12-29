# entry key -> (title, shared words, priority, [(path, range, what, cause)])
SO='src/sessionorc/'; SL='src/shiftlead/'
AF,FR,CLI=SO+'agent_friction.py',SL+'friction.py',SL+'cli.py'
CI,TR,FB=SL+'adapters/claude_code/__init__.py',SL+'adapters/claude_code/transcript.py',SL+'feedback_report.py'
AH,AL,AP=SO+'agent_homes.py',SO+'agent_lifts.py',SO+'agent_promote.py'
AS,AT,WO=SO+'agent_stage.py',SO+'agent_tick.py',SO+'workorders.py'
GS,PR,FI=SO+'gatesweep.py',SO+'promote.py',SL+'findings.py'
QR,ST,TK=SO+'queuereader.py',SO+'stall.py',SL+'ui/ticket.py'
HO,SB,SR=SL+'homes.py',SL+'statebranch.py',SL+'stagerecord.py'
AA,AFI,APA=SL+'stage_audit_add.py',SL+'stage_audit_filing.py',SL+'stage_audit_pass.py'
SE,JM,JT=SL+'stage_end.py',SL+'stage_job_merge.py',SL+'stage_job_tick.py'
TI,SF,JMK=SL+'stage_tick.py',SL+'stage_fetch.py',SL+'stage_job_make.py'
MK,NO,SS=SL+'stage_make.py',SL+'stage_notices.py',SL+'stage_start.py'
FA,TS=SL+'flow_added.py',SL+'team_show.py'
E={}
E['friction']=("No test runs parts of gathering what misled unattended sessions","lines of `ao feedback friction` that no test runs","Low",[
(AF,'34',"`said` asked for this host alone, by name or on a machine that is not the home, is run by no test","#7252"),
(AF,'49-50',"the refusal where a host's read does not finish in time is run by no test","#7252"),
(AF,'62',"an adapter with no agent is passed over by a line no test runs","#7252"),
(AF,'69-72',"an adapter whose profile listing raises is named as failed by lines no test runs","#7252"),
(AF,'96-97',"a profile the adapter does not know is reported by lines no test runs","#7252"),
(FR,'48',"the scripts folder of a checkout that is agent-cadence's own source is taken by a line no test runs","#7252"),
(FR,'53-56',"the pinned tree's scripts folder, and the refusal where it has none, are run by no test","#7252"),
(FR,'75-76',"the refusal where a file of the tools' code cannot be read is run by no test","#7252"),
(FR,'232',"the prose line for a window with no line in it is run by no test","#7252"),
(FR,'240-242',"the prose lines naming a host or adapter that was not read are run by no test","#7252"),
(CLI,'2351',"`--check` given with `--since` or `--until` is refused by a line no test runs","#7252"),
(CLI,'2359',"a run with neither `--since` nor `--check` is refused by a line no test runs","#7252"),
(CLI,'2372-2375',"the words told where the running host agent is too old for the command are run by no test","#7252"),
(CLI,'4604',"a claim the other homes could not be told of is warned about by a line no test runs","#7221"),
])
E['said']=("No test runs a few edges of reading a session's own lines","lines of reading transcripts and names for feedback that no test runs","Low",[
(CI,'1041',"a transcript removed while it is being read is passed over by a line no test runs","#7252"),
(TR,'211-212',"a torn or half-written transcript line is passed over by lines no test runs","#7252"),
(TR,'221',"a reply whose content is one string is read by a line no test runs","#7252"),
(FB,'469',"`gather_pairs` returning the names it gathered is run by no test","#7252"),
])
E['claims']=("No test runs parts of claims, lifts and promotion across two homes","lines of the host agent's work across homes that no test runs","Medium",[
(AH,'154',"a lost claim of a session that has left is passed over by a line no test runs","#7221"),
(AH,'168',"a lost claim that was already ended sends no note, by a line no test runs","#7221"),
(AH,'171-172',"a note that fails after a claim was ended is logged by lines no test runs","#7221"),
(AH,'193-194',"a claim by a home that is held back stands here and says why, by lines no test runs","#7221"),
(AH,'201',"a claim of a session the live list does not yet hold is added to it by a line no test runs","#7221"),
(AH,'205-207',"a claim that cannot be written to the other homes standing here is run by no test","#7221"),
(AH,'291',"a stamp that changes nothing is skipped by a line no test runs","#7218"),
(AH,'294',"a changed stamp marking the repo as changed is run by no test","#7218"),
(AH,'356',"a recent *not ours* answer being kept is run by no test","#7218"),
(AH,'367-369',"the step run when the shared-work question answers *check* is run by no test","#7218"),
(AL,'53-56',"dropping the lift entry of a branch name given up to another home is run by no test","#7269"),
(AL,'73',"the saver asked to drop an entry is run by no test","#7269"),
(AP,'147',"the step run when asking who promotes answers *check* is run by no test","#7245"),
(AP,'172-174',"a slow answer to who promotes starting nothing is run by no test","#7245"),
(AP,'184',"a press in a repo where each home has its own copy going ahead is run by no test","#7245"),
])
E['agent']=("No test runs a few host agent paths where another home holds the work","lines of the host agent's pages and repo readings across homes that no test runs","Low",[
(AS,'328',"a press on a notice another home holds is refused by a line no test runs","#7218"),
(AT,'1250',"stuck work on a home held back being read from its own sessions alone is run by no test","#7218"),
(AT,'6549',"the stuck host-log reading being kept over a repo refresh is run by no test","#7269"),
(AT,'6555',"the other homes' stamp being kept over a repo refresh is run by no test","#7218"),
(WO,'927',"whether a repo is serviced, where another home is listed, is answered by a line no test runs","#7218"),
])
E['lifts']=("No test runs a few refusals of lifting gates, promoting and grouped findings","refusal lines that no test runs","Low",[
(GS,'363',"a ledger read with no default branch is refused by a line no test runs","#7269"),
(GS,'366',"a ledger read whose tree cannot be listed is refused by a line no test runs","#7269"),
(GS,'369',"a ledger that cannot be read at the base is refused by a line no test runs","#7269"),
(GS,'533',"a commit whose head cannot be read is refused by a line no test runs","#7269"),
(GS,'1399-1400',"the host-log sweep answering why it could not read is run by no test","#7269"),
(PR,'550',"the waiting words for a move with no readable time are run by no test","#7245"),
(PR,'1703',"taking over the live tag when the shared work is given to this home is run by no test","#7218"),
(FI,'131',"a grouped entry whose file cannot be read at the head is refused by a line no test runs","#7211"),
(FI,'140',"a grouped entry with no findings left to end is refused by a line no test runs","#7211"),
])
E['queue']=("No test runs the Queue reader's own process or some smaller lines beside it","lines of the Queue's reader and card page that no test runs","Medium",[
(QR,'81',"a message of an unknown kind is refused by a line no test runs","#7156"),
(QR,'160',"the base class's `_exchange` is run by no test","#7156"),
(QR,'235',"an unknown answer from the reader process is refused by a line no test runs","#7156"),
(QR,'285-290',"reading one framed message, or the end of the stream, is run by no test","#7156"),
(QR,'296-298',"the reader process writing an answer is run by no test","#7156"),
(QR,'300-313',"the reader process's loop, a failed derivation among its turns, is run by no test","#7156"),
(QR,'317-323',"the reader process's start and end are run by no test","#7156"),
(QR,'327',"the module's run as a program is run by no test","#7156"),
(ST,'151',"old passes leaving the loop's account are dropped by a line no test runs","#7156"),
(TK,'258',"a ticket card's *Start refused* line is run by no test","#7132"),
(TK,'469',"cutting a void element out of a card's markup is run by no test","#7206"),
])
E['homes']=("No test runs parts of what the homes' shared files decide","lines of reading and writing the homes' shared files that no test runs","Medium",[
(HO,'339',"a record of another home's team for another reference being passed over is run by no test","#7221"),
(HO,'426',"a claim in a repo with no origin standing is run by no test","#7221"),
(HO,'433',"a claim where the state branch is not there yet is run by no test","#7221"),
(HO,'435',"a claim by a home that is held back answering why is run by no test","#7221"),
(HO,'437',"a claim where no other home is listed is run by no test","#7221"),
(HO,'604',"a repo where each home has its own copy being promoted here is run by no test","#7245"),
(HO,'619',"asking who promotes a repo with no origin is run by no test","#7245"),
(HO,'1353',"a stopped team of another home being left out of its audits is run by no test","#7218"),
(HO,'1356-1358',"another home's flow copy that cannot be read is passed over by lines no test runs","#7218"),
(HO,'1440-1441',"a lift line with an unreadable date offering no press is run by no test","#7269"),
(SB,'55',"a team's entry of no readable shape being passed over is run by no test","#7218"),
(SB,'199-200',"a record that is no JSON naming no team is run by no test","#7196"),
(SR,'423-424',"a write span opening where the held tip cannot be read is run by no test","#7196"),
(SR,'448-449',"a shared file that is no JSON being read as absent is run by no test","#7196"),
(SR,'978',"writing an audit run and its fix job in one write is run by no test","#7196"),
])
E['audit']=("No test runs parts of adding to an audit's entry and reading another home's run","lines of the audit's filing and pass that no test runs","Low",[
(AA,'100',"a changed file that is no ledger entry being passed over is run by no test","#7267"),
(AA,'162',"the merge check of a filing whose pull request cannot be read is run by no test","#7267"),
(AFI,'253',"an open entry with no known kind or no finding line being left out is run by no test","#7267"),
(AFI,'410',"a coverage entry with a line that is no finding's line is refused by a line no test runs","#7241"),
(APA,'377',"this home's run being the newest of all homes' is read by a line no test runs","#7218"),
(APA,'857-859',"another home's audit records that cannot be read are reported by lines no test runs","#7218"),
(APA,'867',"an audit another home runs not being started here is run by no test","#7218"),
])
E['end']=("No test runs parts of ending, merging and offering where another home or a bad read is met","lines of the stage end, the job merge and the job pass that no test runs","Medium",[
(SE,'1205-1206',"reading a filing pull request for the end check is run by no test","#7267"),
(SE,'1215',"a filing pull request the forge does not give is answered by a line no test runs","#7267"),
(SE,'1402',"an entry file that does not hold one entry being passed over is run by no test","#7267"),
(JM,'214-215',"the merge gate's answer where the begun-entry check raises is run by no test","#7267"),
(JM,'219',"asking origin again just before a merge, with another home listed, is run by no test","#7196"),
(JM,'225',"a merge stopped because the record became another home's is run by no test","#7196"),
(JT,'389',"a closed row being passed over among the pull requests is run by no test","#7218"),
(JT,'623-626',"a pull request another home would begin being offered no job here is run by no test","#7218"),
(JT,'628-629',"a home that does not do the shared work keeping only its teams' open jobs is run by no test","#7218"),
])
E['tick']=("No test runs parts of the stage pass where another home is listed or a read fails","lines of the stage tick and offers that no test runs","Medium",[
(TI,'617',"a live check whose entry cannot be read from main being passed over is run by no test","#7269"),
(TI,'621-623',"a failed read of which home saw the press is logged by lines no test runs","#7269"),
(TI,'638-640',"a promote block that cannot be read being taken as each home's own is run by no test","#7218"),
(TI,'647',"an entry that is no live check being passed over is run by no test","#7218"),
(TI,'655-658',"a live check left waiting because git cannot be read is run by no test","#7218"),
(TI,'769-771',"a notice another home holds saying where to press it is run by no test","#7218"),
(TI,'1366',"gathering the audit keys for the other homes' runs is run by no test","#7218"),
(TI,'1372',"the audits' reading of the other homes is run by no test","#7218"),
(SF,'729',"the act's own reading of what holds a pull request is run by no test","#7221"),
(JMK,'85',"a job not made because another home does the shared work is run by no test","#7218"),
])
E['small']=("No test runs three small writes and reads of the stage records","single lines of the stage records that no test runs","Low",[
(MK,'116',"writing the closed entry of a record sent back to design is run by no test","#7196"),
(NO,'264',"writing the dismissal of an audit's notice is run by no test","#7196"),
(SS,'382',"a repo brief with no checkout or a bad path being none is run by no test","#7264"),
])
E['flows']=("No test runs a few failed reads when a repo's flow and audits are shown","lines of failed reads that no test runs","Low",[
(FA,'56-57',"a repo file that cannot be read being answered as absent is run by no test","#7264"),
(TS,'655-656',"a failed read of which home runs the audits is logged by lines no test runs","#7218"),
(TS,'682-683',"an audit whose other home's record cannot be read being left out is run by no test","#7218"),
])
