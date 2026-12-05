/* Parse only supplied source strings using an operator-installed TypeScript AST.
 * No target module loading, project config, compiler plugins or type checking. */
"use strict";
const fs=require("node:fs");
const ts=require(process.argv[2]);
const MAX=60, PER_FILE=300;
const routePattern=/^\/[A-Za-z0-9_./{}:-]{0,180}$/;
const extKind=p=>p.endsWith(".tsx")?ts.ScriptKind.TSX:p.endsWith(".jsx")?ts.ScriptKind.JSX:/\.(ts|mts|cts)$/.test(p)?ts.ScriptKind.TS:ts.ScriptKind.JS;
function name(n){if(!n)return "";if(ts.isIdentifier(n))return n.text;if(n.kind===ts.SyntaxKind.ThisKeyword)return "this";if(ts.isPropertyAccessExpression(n)){const p=name(n.expression);return p?p+"."+n.name.text:"";}return "";}
function shape(n,depth=0){if(!n)return "none";if(depth>2)return "<"+ts.SyntaxKind[n.kind]+">";const v=name(n);if(v)return v.slice(0,180);if(ts.isCallExpression(n))return (name(n.expression)||"<callable>")+"(…)";if(ts.isElementAccessExpression(n))return shape(n.expression,depth+1)+"[…]";if(ts.isStringLiteralLike(n))return "<string>";if(ts.isNumericLiteral(n))return "<number>";return "<"+ts.SyntaxKind[n.kind]+">";}
function propName(n){return n&&(ts.isIdentifier(n)||ts.isStringLiteral(n))?n.text:"";}
function parse({path,source}){
 const file=ts.createSourceFile(path,source,ts.ScriptTarget.Latest,true,extKind(path));
 if(file.parseDiagnostics.length)return {path,error:"typescript_parse_error"};
 const imports={},functions=[];let limited=false;
 const line=n=>file.getLineAndCharacterOfPosition(n.getStart(file)).line+1;
 function append(row,field,value){if(row[field].length<MAX)row[field].push(value);else row.limited=true;}
 function collect(node,qualified,kind){
  if(!qualified||!node.body)return;
  if(functions.length>=PER_FILE){limited=true;return;}
  const row={id:"code://"+path+"#"+qualified,path,name:qualified,line:line(node),kind,
   parameters:node.parameters.map(p=>shape(p.name)).slice(0,MAX),description:"",
   calls:[],assignments:[],returns:[],routes:[],limited:false,authority:"static_candidate_not_runtime"};
  function visit(n){
   if(ts.isFunctionLike(n)||ts.isClassLike(n))return; // nested scopes are not attributed to their parent
   if(ts.isCallExpression(n)){
    const callee=name(n.expression)||"<dynamic>";
    append(row,"calls",{callee,line:line(n),arguments:n.arguments.slice(0,12).map(a=>shape(a))});
    if(callee==="fetch"&&n.arguments.length&&ts.isStringLiteral(n.arguments[0])&&routePattern.test(n.arguments[0].text)){
     let method="GET",opts=n.arguments[1];
     if(opts){method=null;if(ts.isObjectLiteralExpression(opts)){const p=opts.properties.find(x=>ts.isPropertyAssignment(x)&&propName(x.name)==="method");if(p&&ts.isStringLiteral(p.initializer))method=p.initializer.text.toUpperCase();else if(!p&&opts.properties.every(x=>ts.isPropertyAssignment(x)))method="GET";}}
     if(["GET","POST","PUT","PATCH","DELETE"].includes(method))append(row,"routes",{role:"client",method,path:n.arguments[0].text,line:line(n)});
    }
   }
   if(ts.isVariableDeclaration(n)&&n.initializer)append(row,"assignments",{line:line(n),target:shape(n.name),value:shape(n.initializer)});
   if(ts.isBinaryExpression(n)&&n.operatorToken.kind===ts.SyntaxKind.EqualsToken)append(row,"assignments",{line:line(n),target:shape(n.left),value:shape(n.right)});
   if(ts.isReturnStatement(n))append(row,"returns",{line:line(n),value:shape(n.expression)});
   ts.forEachChild(n,visit);
  }
  if(ts.isBlock(node.body))ts.forEachChild(node.body,visit);
  else {append(row,"returns",{line:line(node.body),value:shape(node.body)});visit(node.body);}
  functions.push(row);
 }
 for(const n of file.statements){
  if(ts.isImportDeclaration(n)&&ts.isStringLiteral(n.moduleSpecifier)&&n.importClause&&!n.importClause.isTypeOnly){
   const b=n.importClause.namedBindings,module=n.moduleSpecifier.text;
   if(b&&ts.isNamespaceImport(b))imports[b.name.text]={module,member:null};
   if(b&&ts.isNamedImports(b))for(const x of b.elements)if(!x.isTypeOnly)imports[x.name.text]={module,member:(x.propertyName||x.name).text};
  }else if(ts.isFunctionDeclaration(n))collect(n,n.name?.text,"function");
  else if(ts.isClassDeclaration(n)&&n.name)for(const m of n.members){if(ts.isMethodDeclaration(m))collect(m,n.name.text+"."+propName(m.name),"method");}
  else if(ts.isVariableStatement(n))for(const d of n.declarationList.declarations){if(ts.isIdentifier(d.name)&&d.initializer&&(ts.isArrowFunction(d.initializer)||ts.isFunctionExpression(d.initializer)))collect(d.initializer,d.name.text,"function");}
 }
 return {path,language:"javascript",imports,functions,limited};
}
const input=JSON.parse(fs.readFileSync(0,"utf8"));
process.stdout.write(JSON.stringify(input.map(f=>{try{return parse(f)}catch{return {path:f.path,error:"typescript_parse_failed"}}})));
