package
{
   import flash.events.Event;
   import flash.utils.Dictionary;
   import net.wg.gui.lobby.techtree.nodes.ResearchItem;
   
   [Embed(source="/_assets/assets.swf", symbol="symbol150")]
   public dynamic class ResearchItemNode extends ResearchItem
   {
      
      public var __setPropDict:Dictionary = new Dictionary(true);
      
      public var __lastFrameProp:int = -1;
      
      public function ResearchItemNode()
      {
         addFrameScript(9,this.frame10,19,this.frame20,29,this.frame30,39,this.frame40,49,this.frame50,59,this.frame60,69,this.frame70,79,this.frame80,89,this.frame90,99,this.frame100,109,this.frame110,119,this.frame120,129,this.frame130,139,this.frame140,149,this.frame150,159,this.frame160,169,this.frame170,179,this.frame180,189,this.frame190,199,this.frame200,209,this.frame210,219,this.frame220,229,this.frame230,239,this.frame240,249,this.frame250,259,this.frame260,269,this.frame270,279,this.frame280,289,this.frame290,299,this.frame300,309,this.frame310,319,this.frame320,329,this.frame330,339,this.frame340,349,this.frame350,359,this.frame360);
         super();
         this.__setProp_typeIcon_ResearchItemNode_typeIcon_0();
         addEventListener(Event.FRAME_CONSTRUCTED,this.__setProp_handler,false,0,true);
      }
      
      internal function __setProp_typeIcon_ResearchItemNode_typeIcon_0() : *
      {
         try
         {
            typeIcon["componentInspectorSetting"] = true;
         }
         catch(e:Error)
         {
         }
         typeIcon.UIID = 19529751;
         typeIcon.enabled = true;
         typeIcon.enableInitCallback = false;
         typeIcon.visible = true;
         try
         {
            typeIcon["componentInspectorSetting"] = false;
         }
         catch(e:Error)
         {
         }
      }
      
      internal function __setProp_xpLabel_ResearchItemNode_experience(param1:int) : *
      {
         if(xpLabel != null && param1 >= 1 && param1 <= 60 && (this.__setPropDict[xpLabel] == undefined || !(int(this.__setPropDict[xpLabel]) >= 1 && int(this.__setPropDict[xpLabel]) <= 60)))
         {
            this.__setPropDict[xpLabel] = param1;
            try
            {
               xpLabel["componentInspectorSetting"] = true;
            }
            catch(e:Error)
            {
            }
            xpLabel.UIID = 19529748;
            xpLabel.enabled = true;
            xpLabel.enableInitCallback = false;
            xpLabel.state = "locked";
            xpLabel.visible = true;
            xpLabel.xpLabel = "xpCostLabel";
            try
            {
               xpLabel["componentInspectorSetting"] = false;
            }
            catch(e:Error)
            {
            }
         }
      }
      
      internal function __setProp_button_ResearchItemNode_experience(param1:int) : *
      {
         if(button != null && param1 >= 61 && param1 <= 110 && (this.__setPropDict[button] == undefined || !(int(this.__setPropDict[button]) >= 61 && int(this.__setPropDict[button]) <= 110)))
         {
            this.__setPropDict[button] = param1;
            try
            {
               button["componentInspectorSetting"] = true;
            }
            catch(e:Error)
            {
            }
            button.UIID = 19529749;
            button.action = "unlock";
            button.autoRepeat = false;
            button.autoSize = "none";
            button.data = "";
            button.enabled = true;
            button.enableInitCallback = false;
            button.focusable = true;
            button.imgSubstitution = {
               "subString":"{icon}",
               "source":"button_xp_cost_icon",
               "baseLineY":13,
               "width":16,
               "height":16
            };
            button.label = "";
            button.selected = false;
            button.soundId = "";
            button.soundType = "normal";
            button.toggle = false;
            button.visible = true;
            try
            {
               button["componentInspectorSetting"] = false;
            }
            catch(e:Error)
            {
            }
         }
      }
      
      internal function __setProp_button_ResearchItemNode_experience_1(param1:int) : *
      {
         if(button != null && param1 >= 111 && param1 <= 160 && (this.__setPropDict[button] == undefined || !(int(this.__setPropDict[button]) >= 111 && int(this.__setPropDict[button]) <= 160)))
         {
            this.__setPropDict[button] = param1;
            try
            {
               button["componentInspectorSetting"] = true;
            }
            catch(e:Error)
            {
            }
            button.UIID = 19529749;
            button.action = "buy";
            button.autoRepeat = false;
            button.autoSize = "none";
            button.data = "";
            button.enabled = true;
            button.enableInitCallback = false;
            button.focusable = true;
            button.imgSubstitution = {
               "subString":"{icon}",
               "source":"button_credits_icon",
               "baseLineY":13,
               "width":16,
               "height":16
            };
            button.label = "";
            button.selected = false;
            button.soundId = "";
            button.soundType = "normal";
            button.toggle = false;
            button.visible = true;
            try
            {
               button["componentInspectorSetting"] = false;
            }
            catch(e:Error)
            {
            }
         }
      }
      
      internal function __setProp_actionPrice_ResearchItemNode_actionPriceIco_110(param1:int) : *
      {
         if(actionPrice != null && param1 >= 111 && param1 <= 160 && (this.__setPropDict[actionPrice] == undefined || !(int(this.__setPropDict[actionPrice]) >= 111 && int(this.__setPropDict[actionPrice]) <= 160)))
         {
            this.__setPropDict[actionPrice] = param1;
            try
            {
               actionPrice["componentInspectorSetting"] = true;
            }
            catch(e:Error)
            {
            }
            actionPrice.UIID = 19529750;
            actionPrice.enabled = true;
            actionPrice.enableInitCallback = false;
            actionPrice.ico = "credits";
            actionPrice.iconPosition = "right";
            actionPrice.state = "techTreeMod";
            actionPrice.textColorType = "iconColor";
            actionPrice.textFont = "$FieldFont";
            actionPrice.textSize = 12;
            actionPrice.textYOffset = 0;
            actionPrice.tooltipEnabled = true;
            actionPrice.visible = true;
            try
            {
               actionPrice["componentInspectorSetting"] = false;
            }
            catch(e:Error)
            {
            }
         }
      }
      
      internal function __setProp_handler(param1:Object) : *
      {
         var _loc2_:int = int(currentFrame);
         if(this.__lastFrameProp == _loc2_)
         {
            return;
         }
         this.__lastFrameProp = _loc2_;
         this.__setProp_xpLabel_ResearchItemNode_experience(_loc2_);
         this.__setProp_button_ResearchItemNode_experience(_loc2_);
         this.__setProp_button_ResearchItemNode_experience_1(_loc2_);
         this.__setProp_actionPrice_ResearchItemNode_actionPriceIco_110(_loc2_);
      }
      
      internal function frame10() : *
      {
         stop();
      }
      
      internal function frame20() : *
      {
         stop();
      }
      
      internal function frame30() : *
      {
         stop();
      }
      
      internal function frame40() : *
      {
         stop();
      }
      
      internal function frame50() : *
      {
         stop();
      }
      
      internal function frame60() : *
      {
         stop();
      }
      
      internal function frame70() : *
      {
         stop();
      }
      
      internal function frame80() : *
      {
         stop();
      }
      
      internal function frame90() : *
      {
         stop();
      }
      
      internal function frame100() : *
      {
         stop();
      }
      
      internal function frame110() : *
      {
         stop();
      }
      
      internal function frame120() : *
      {
         stop();
      }
      
      internal function frame130() : *
      {
         stop();
      }
      
      internal function frame140() : *
      {
         stop();
      }
      
      internal function frame150() : *
      {
         stop();
      }
      
      internal function frame160() : *
      {
         stop();
      }
      
      internal function frame170() : *
      {
         stop();
      }
      
      internal function frame180() : *
      {
         stop();
      }
      
      internal function frame190() : *
      {
         stop();
      }
      
      internal function frame200() : *
      {
         stop();
      }
      
      internal function frame210() : *
      {
         stop();
      }
      
      internal function frame220() : *
      {
         stop();
      }
      
      internal function frame230() : *
      {
         stop();
      }
      
      internal function frame240() : *
      {
         stop();
      }
      
      internal function frame250() : *
      {
         stop();
      }
      
      internal function frame260() : *
      {
         stop();
      }
      
      internal function frame270() : *
      {
         stop();
      }
      
      internal function frame280() : *
      {
         stop();
      }
      
      internal function frame290() : *
      {
         stop();
      }
      
      internal function frame300() : *
      {
         stop();
      }
      
      internal function frame310() : *
      {
         stop();
      }
      
      internal function frame320() : *
      {
         stop();
      }
      
      internal function frame330() : *
      {
         stop();
      }
      
      internal function frame340() : *
      {
         stop();
      }
      
      internal function frame350() : *
      {
         stop();
      }
      
      internal function frame360() : *
      {
         stop();
      }
   }
}

