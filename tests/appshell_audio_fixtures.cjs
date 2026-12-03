function tone() {
  const rate=22050,count=rate*2,buf=Buffer.alloc(44+count*2);
  buf.write('RIFF');buf.writeUInt32LE(buf.length-8,4);buf.write('WAVEfmt ',8);buf.writeUInt32LE(16,16);buf.writeUInt16LE(1,20);buf.writeUInt16LE(1,22);buf.writeUInt32LE(rate,24);buf.writeUInt32LE(rate*2,28);buf.writeUInt16LE(2,32);buf.writeUInt16LE(16,34);buf.write('data',36);buf.writeUInt32LE(count*2,40);
  for(let i=0;i<count;i++)buf.writeInt16LE(Math.round(Math.sin(2*Math.PI*440*i/rate)*8192),44+i*2);return buf;
}
module.exports = { tone };
