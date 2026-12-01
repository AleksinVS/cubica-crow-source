/** One fixed Python process, one admitted staging directory, bounded NDJSON. */
import {spawn} from 'node:child_process';
import {fileURLToPath} from 'node:url';
import AjvModule, {type ValidateFunction} from 'ajv';
import schema from '../../../docs/architecture/schemas/product-knowledge/crow-engine.schema.json' with {type:'json'};
import type {Request, ModelCall, Result} from './generated/crow-engine.ts';

const Ajv = AjvModule as unknown as new(options: object) => {addSchema(s: object): void;getSchema(s: string): ValidateFunction | undefined};
const ajv = new Ajv({strict:false,allErrors:true}); ajv.addSchema(schema);
export function validateCrowMessage<T>(name: 'request' | 'model_call' | 'model_response' | 'result' | 'tombstones', value: unknown): T {
  if (!ajv.getSchema(`${schema.$id}#/$defs/${name}`)?.(value)) throw new CrowRunnerError('invalid_message');
  return value as T;
}
export class CrowRunnerError extends Error {
  constructor(readonly code: 'invalid_message'|'policy_denied'|'cancelled'|'unknown_outcome'|'process_failed'|'timeout') {super(`CROW operation stopped: ${code}.`);}
}
export type CrowModelCallback = (call: ModelCall) => Promise<Record<string, unknown>>;
export interface CrowRunner {run(request: Request, callback: CrowModelCallback, signal?: AbortSignal): Promise<Result>;}
export interface PythonCrowRunnerOptions {readonly pythonExecutable: string; readonly timeoutMs?: number; readonly maxProtocolBytes?: number;}
export class PythonCrowRunner implements CrowRunner {
  constructor(private readonly options: PythonCrowRunnerOptions) {
    if (!options.pythonExecutable.startsWith('/')) throw new TypeError('Python executable must be operator-configured and absolute.');
  }
  async run(request: Request, callback: CrowModelCallback, signal?: AbortSignal): Promise<Result> {
    validateCrowMessage('request',request);
    if (request.operation === 'ask') throw new CrowRunnerError('policy_denied');
    if (signal?.aborted) throw new CrowRunnerError('cancelled');
    // Resolve a Node filesystem directory, not a Webpack URL asset.
    const moduleUrl = import.meta.url;
    const source = fileURLToPath(new URL('../../knowledge-engine/src', moduleUrl));
    // Next.js adds a required NODE_ENV to ProcessEnv; this Python child keeps
    // its deliberately closed environment instead of inheriting Node settings.
    const child = spawn(this.options.pythonExecutable,['-B','-m','cubica_knowledge_engine.stdio'],{
      cwd:request.bundle, env:{PATH:'/usr/bin:/bin',HOME:request.bundle,PYTHONPATH:source,PYTHONDONTWRITEBYTECODE:'1',PYTHONNOUSERSITE:'1'} as unknown as NodeJS.ProcessEnv,stdio:['pipe','pipe','pipe'],shell:false
    });
    const limit = this.options.maxProtocolBytes ?? 16*1024*1024;
    return new Promise<Result>((resolve,reject) => {
      let buffer='', total=0, finished=false, final:Result|undefined, chain=Promise.resolve();
      const terminate = (error: unknown) => {if(finished)return;finished=true;clearTimeout(timer);signal?.removeEventListener('abort',abort);child.kill('SIGKILL');reject(error instanceof CrowRunnerError ? error : new CrowRunnerError('process_failed'));};
      const abort = () => terminate(new CrowRunnerError('cancelled'));
      const timer=setTimeout(()=>terminate(new CrowRunnerError('timeout')),this.options.timeoutMs ?? 120000); timer.unref?.();
      signal?.addEventListener('abort',abort,{once:true});
      // stderr may contain provider or corpus data: drain it without logging or exposing it.
      child.stderr.on('data',()=>{}); child.on('error',()=>terminate(new CrowRunnerError('process_failed')));
      child.stdin.on('error',()=>terminate(new CrowRunnerError('process_failed')));
      child.stdout.setEncoding('utf8');
      child.stdout.on('data',(chunk:string)=>{
        total+=Buffer.byteLength(chunk); if(total>limit){terminate(new CrowRunnerError('invalid_message'));return;}
        buffer+=chunk;
        let newline:number;
        while((newline=buffer.indexOf('\n'))>=0){ const line=buffer.slice(0,newline);buffer=buffer.slice(newline+1);
          chain=chain.then(async()=>{
            if(finished)return;
            let value:unknown;try{value=JSON.parse(line);}catch{throw new CrowRunnerError('invalid_message');}
            if(final)throw new CrowRunnerError('invalid_message');
            if((value as {kind?:string})?.kind==='model_call'){
              const call=validateCrowMessage<ModelCall>('model_call',value);
              if(call.request_id!==request.id)throw new CrowRunnerError('invalid_message');
              const payload=await callback(call);
              if(finished || signal?.aborted)throw new CrowRunnerError('cancelled');
              const response={version:1,kind:'model_response',id:call.id,ok:true,payload};
              validateCrowMessage('model_response',response);
              const bytes=JSON.stringify(response)+'\n';if(Buffer.byteLength(bytes)>limit)throw new CrowRunnerError('invalid_message');
              child.stdin.write(bytes);
            } else {
              final=validateCrowMessage<Result>('result',value);
              if(final.id!==request.id || (final.ok && (final.space_id!==request.space_id || final.revision!==request.revision)))throw new CrowRunnerError('invalid_message');
            }
          }).catch(terminate);
        }
      });
      child.on('close',(code)=>{void chain.then(()=>{
        if(finished)return;
        if(code!==0 || buffer.length || !final) {terminate(new CrowRunnerError('process_failed'));return;}
        finished=true;clearTimeout(timer);signal?.removeEventListener('abort',abort);
        if(!final.ok){reject(new CrowRunnerError(final.error==='unknown_outcome'?'unknown_outcome':final.error==='policy_denied'||final.error==='auth_denied'?'policy_denied':'process_failed'));return;}
        resolve(final);
      });});
      const encoded=JSON.stringify(request)+'\n';if(Buffer.byteLength(encoded)>limit){terminate(new CrowRunnerError('invalid_message'));return;}
      child.stdin.write(encoded);
    });
  }
}
