// Each scene: crop = [x, y, width] in screenshot pixels (2x captures at 1440x900), pan = pixels to scroll down,
// hl = [x, y, w, h] box to highlight, d = seconds.
window.DUR={outro:3.2};
window.SCENES=[
 {n:'01',title:'Drop in your paper',sub:'A PDF, or the LaTeX source as a .zip for the notation and number checks.',img:'s2-file.png',crop:[300,240,1600],pan:0,hl:[748,328,1032,160],d:3.2},
 {n:'02',title:'Pick your venue',sub:'187 conferences, journals and workshops, with their page limits and review rules.',img:'s3-venue.png',crop:[300,240,1600],pan:0,hl:[748,540,760,90],d:3.2},
 {n:'03',title:'See what will be checked',sub:'Nine checks, one report. Each tile says what it still needs from you.',img:'s4-results.png',crop:[1160,420,1500],pan:0,hl:[1880,620,680,620],d:3.6},
 {n:'04',title:'Help when you want it',sub:'Click any ? to open a short guide: what to enter and which checks it turns on.',img:'s3b-help.png',crop:[1300,0,1580],pan:0,hl:[2090,20,780,520],d:3.8},
 {n:'05',title:'Get a readiness score',sub:'Problems that can get you desk-rejected come first, biggest first.',img:'s4-results.png',crop:[300,1440,1500],pan:0,hl:[340,1530,240,130],d:3.6},
 {n:'06',title:'Fix every finding',sub:'Each problem shows where it is, the quoted text, and how to fix it.',img:'s4-results.png',crop:[300,3150,1500],pan:900,d:4.2},
 {n:'07',title:'Hand it to your AI',sub:'Copy the report for ChatGPT, Claude or Gemini, or save it as Markdown.',img:'s4-results.png',crop:[300,2700,1500],pan:0,hl:[340,2880,900,90],d:3.4},
];
