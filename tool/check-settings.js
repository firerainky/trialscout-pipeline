import 'dotenv/config';
const [major, minor] = process.versions.node.split('.').map(Number);
if (major < 22 || (major === 22 && minor < 13)) process.exit(1);
const missing = ['LLM_API_KEY', 'SERPER_API_KEY'].filter(name => {
    const value = process.env[name]?.trim();
    return !value || value.startsWith('your_');
});
console.log(missing.length ? 'Discovery: set ' + missing.join(', ') : 'Discovery: keys present');
